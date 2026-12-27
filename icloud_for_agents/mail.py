"""iCloud Mail over IMAP (read-only by design).

Folders are opened with EXAMINE (read-only) and bodies are fetched with
BODY.PEEK, so reading never marks a message as seen. The only write this
module performs is the optional IMAP APPEND of a draft into the Drafts
folder, which the agent must ask for explicitly.
"""

from __future__ import annotations

import base64
import email
import email.header
import email.utils
import imaplib
import re
import ssl
import time
from email import policy
from email.message import EmailMessage, Message
from html.parser import HTMLParser
from typing import Iterable, List, Optional, Tuple

from . import sanitize
from .config import Config

PAGE_SIZE = 8000
MAX_FULL_FETCH = 20 * 1024 * 1024     # bytes; larger messages are fetched partially
PARTIAL_FETCH = 5 * 1024 * 1024
MAX_SEARCH_LIMIT = 100

_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


class MailError(Exception):
    pass


# ------------------------------------------------------ modified UTF-7
def decode_mutf7(name: str) -> str:
    """Decode an IMAP modified UTF-7 mailbox name (RFC 3501 5.1.3)."""
    out = []
    i = 0
    while i < len(name):
        ch = name[i]
        if ch == "&":
            j = name.find("-", i)
            if j == -1:
                out.append(name[i:])
                break
            chunk = name[i + 1:j]
            if chunk == "":
                out.append("&")
            else:
                b64 = chunk.replace(",", "/")
                b64 += "=" * (-len(b64) % 4)
                out.append(base64.b64decode(b64).decode("utf-16-be"))
            i = j + 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def encode_mutf7(name: str) -> str:
    out: List[str] = []
    buf: List[str] = []

    def flush() -> None:
        if buf:
            b64 = base64.b64encode("".join(buf).encode("utf-16-be")).decode("ascii")
            out.append("&" + b64.rstrip("=").replace("/", ",") + "-")
            buf.clear()

    for ch in name:
        if 0x20 <= ord(ch) <= 0x7E:
            flush()
            out.append("&-" if ch == "&" else ch)
        else:
            buf.append(ch)
    flush()
    return "".join(out)


def quote_imap(value: str) -> str:
    if any(c in value for c in "\r\n\x00"):
        raise MailError("invalid characters in IMAP argument")
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def mailbox_arg(folder: str) -> str:
    return quote_imap(encode_mutf7(folder))


# ------------------------------------------------------------ LIST parse
_LIST_RE = re.compile(r'^\((?P<flags>[^)]*)\)\s+(?P<delim>"(?:[^"\\]|\\.)*"|NIL)\s+(?P<name>.*)$')


def _unquote(s: str) -> str:
    s = s.strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        return re.sub(r'\\(.)', r'\1', s[1:-1])
    return s


def parse_list_response(data: Iterable) -> List[dict]:
    folders = []
    for item in data:
        if item is None:
            continue
        literal_name = None
        if isinstance(item, tuple):
            line = item[0].decode("utf-8", "replace")
            literal_name = item[1].decode("utf-8", "replace")
        else:
            line = item.decode("utf-8", "replace")
        m = _LIST_RE.match(line.strip())
        if not m:
            continue
        flags = [f for f in m.group("flags").split() if f]
        raw_name = literal_name if literal_name is not None else _unquote(m.group("name"))
        delim = None if m.group("delim") == "NIL" else _unquote(m.group("delim"))
        folders.append({
            "name": decode_mutf7(raw_name),
            "raw_name": raw_name,
            "delimiter": delim,
            "flags": flags,
            "selectable": "\\Noselect" not in flags and "\\NonExistent" not in flags,
        })
    return folders


# ----------------------------------------------------------- FETCH parse
_SEQ_RE = re.compile(r"^\s*(\d+)\s+\(")


def parse_fetch_response(data: Iterable) -> List[dict]:
    """Turn imaplib FETCH output into records with uid, flags, size, literal."""
    records: List[dict] = []
    cur: Optional[dict] = None
    for item in data:
        if item is None:
            continue
        if isinstance(item, tuple):
            meta = item[0].decode("ascii", "replace")
            literal = item[1]
            m = _SEQ_RE.match(meta)
            if m:
                cur = {"seq": int(m.group(1)), "meta": meta, "literal": literal}
                records.append(cur)
            elif cur is not None:
                cur["meta"] += " " + meta
                if cur.get("literal") is None:
                    cur["literal"] = literal
        else:
            text = item.decode("ascii", "replace")
            m = _SEQ_RE.match(text)
            if m:
                cur = {"seq": int(m.group(1)), "meta": text, "literal": None}
                records.append(cur)
            elif cur is not None:
                cur["meta"] += " " + text
    for rec in records:
        meta = rec["meta"]
        m = re.search(r"\bUID\s+(\d+)", meta)
        rec["uid"] = int(m.group(1)) if m else None
        m = re.search(r"\bFLAGS\s+\(([^)]*)\)", meta)
        rec["flags"] = m.group(1).split() if m else []
        m = re.search(r"\bRFC822\.SIZE\s+(\d+)", meta)
        rec["size"] = int(m.group(1)) if m else None
    return records


# -------------------------------------------------------------- SEARCH
def imap_date(value: str) -> str:
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", (value or "").strip())
    if not m:
        raise MailError("since must be YYYY-MM-DD")
    year, month, day = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if not 1 <= month <= 12 or not 1 <= day <= 31:
        raise MailError("since must be a valid date (YYYY-MM-DD)")
    return "%02d-%s-%04d" % (day, _MONTHS[month - 1], year)


def build_search_criteria(from_: Optional[str] = None, subject: Optional[str] = None,
                          since: Optional[str] = None, unread: Optional[bool] = None
                          ) -> Tuple[List[str], Optional[bytes]]:
    """Return (criteria tokens, literal) for UID SEARCH.

    imaplib can send one literal per command and it goes last, so at most one
    non-ASCII text criterion is supported; it is sent as a UTF-8 literal.
    """
    tokens: List[str] = []
    literal_key: Optional[str] = None
    literal: Optional[bytes] = None
    if since:
        tokens += ["SINCE", imap_date(since)]
    if unread is True:
        tokens.append("UNSEEN")
    elif unread is False:
        tokens.append("SEEN")
    for key, value in (("FROM", from_), ("SUBJECT", subject)):
        if not value:
            continue
        if any(c in value for c in "\r\n\x00"):
            raise MailError("invalid characters in %s" % key.lower())
        if value.isascii():
            tokens += [key, quote_imap(value)]
        else:
            if literal is not None:
                raise MailError("only one non-ASCII search field is supported per search in v0.1")
            literal_key, literal = key, value.encode("utf-8")
    if literal is not None:
        tokens = ["CHARSET", "UTF-8"] + tokens + [literal_key]
    if not tokens:
        tokens = ["ALL"]
    return tokens, literal


# ------------------------------------------------------------- parsing
class _HTMLToText(HTMLParser):
    _BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6",
              "table", "section", "article", "blockquote", "pre", "hr"}
    _SKIP = {"script", "style", "head", "title", "noscript", "template"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: List[str] = []
        self._skip = 0
        self._pending_href: Optional[str] = None

    def handle_starttag(self, tag, attrs):
        if tag in self._SKIP:
            self._skip += 1
        if tag in self._BLOCK:
            self.parts.append("\n")
        if tag == "a":
            href = dict(attrs).get("href")
            if href and href.startswith(("http://", "https://", "mailto:")):
                self._pending_href = href
        if tag == "li":
            self.parts.append("- ")

    def handle_endtag(self, tag):
        if tag in self._SKIP and self._skip:
            self._skip -= 1
        if tag == "a" and self._pending_href:
            self.parts.append(" <%s>" % self._pending_href)
            self._pending_href = None
        if tag in self._BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)

    def text(self) -> str:
        raw = "".join(self.parts)
        raw = re.sub(r"[ \t\r\f\v]+", " ", raw)
        raw = re.sub(r" *\n *", "\n", raw)
        return re.sub(r"\n{3,}", "\n\n", raw).strip()


def html_to_text(html: str) -> str:
    parser = _HTMLToText()
    try:
        parser.feed(html)
        parser.close()
    except Exception:  # malformed HTML: fall back to tag stripping
        return re.sub(r"<[^>]+>", " ", html)
    return parser.text()


def _part_text(part: Message) -> str:
    try:
        content = part.get_content()
        if isinstance(content, bytes):
            content = content.decode("utf-8", "replace")
        return content
    except Exception:
        payload = part.get_payload(decode=True) or b""
        charset = part.get_content_charset() or "utf-8"
        try:
            return payload.decode(charset, "replace")
        except LookupError:
            return payload.decode("utf-8", "replace")


def _header(msg: Message, name: str) -> str:
    value = msg.get(name)
    if value is None:
        return ""
    try:
        return str(value)
    except Exception:
        return str(email.header.make_header(email.header.decode_header(value)))


def _iso_date(value: str) -> Optional[str]:
    if not value:
        return None
    try:
        return email.utils.parsedate_to_datetime(value).isoformat()
    except (TypeError, ValueError, IndexError):
        return None


def parse_message(raw: bytes) -> dict:
    """Parse RFC 822 bytes into a plain dict (text body, headers, attachments)."""
    msg = email.message_from_bytes(raw, policy=policy.default)
    plain: List[str] = []
    html: List[str] = []
    attachments: List[dict] = []
    for part in msg.walk():
        if part.is_multipart():
            continue
        ctype = part.get_content_type()
        disposition = (part.get_content_disposition() or "").lower()
        filename = part.get_filename()
        if disposition == "attachment" or (filename and disposition != "inline"):
            payload = part.get_payload(decode=True) or b""
            attachments.append({
                "filename": sanitize.clean(filename or ""),
                "content_type": ctype,
                "size": len(payload),
            })
            continue
        if ctype == "text/plain":
            plain.append(_part_text(part))
        elif ctype == "text/html":
            html.append(_part_text(part))
    if plain:
        body, body_format = "\n\n".join(plain), "text/plain"
    elif html:
        body, body_format = html_to_text("\n".join(html)), "text/html->text"
    else:
        body, body_format = "", "none"
    body = body.replace("\r\n", "\n")
    body, removed = sanitize.strip_invisible(body)
    headers = {}
    for name in ("From", "To", "Cc", "Reply-To", "Subject", "Date", "Message-ID"):
        value, n = sanitize.strip_invisible(_header(msg, name))
        removed += n
        headers[name.lower().replace("-", "_")] = value
    return {
        "headers": headers,
        "date_iso": _iso_date(headers["date"]),
        "body": body,
        "body_format": body_format,
        "attachments": attachments,
        "invisible_chars_removed": removed,
    }


def parse_header_block(raw: bytes) -> dict:
    msg = email.message_from_bytes(raw or b"", policy=policy.default)
    out = {}
    for name in ("From", "To", "Subject", "Date", "Message-ID"):
        out[name.lower().replace("-", "_")] = sanitize.clean(_header(msg, name))
    out["date_iso"] = _iso_date(out["date"])
    return out


# --------------------------------------------------------------- client
class ImapMailbox:
    """Thin read-first wrapper around imaplib.IMAP4_SSL."""

    def __init__(self, cfg: Config, password: str, imap_factory=None) -> None:
        self.cfg = cfg
        self._password = password
        self._factory = imap_factory or (lambda host, port: imaplib.IMAP4_SSL(
            host, port, ssl_context=ssl.create_default_context()))
        self._conn = None

    # connection ----------------------------------------------------------
    def connect(self):
        if self._conn is not None:
            return self._conn
        conn = self._factory(self.cfg.imap_host, self.cfg.imap_port)
        last_error = None
        for login in self.cfg.imap_login_candidates():
            try:
                conn.login(login, self._password)
                self._conn = conn
                return conn
            except imaplib.IMAP4.error as exc:
                last_error = exc
        try:
            conn.logout()
        except Exception:
            pass
        raise MailError("IMAP login failed for %s (check the app-specific password): %s"
                        % (self.cfg.username, sanitize.scrub(str(last_error))))

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.logout()
            except Exception:
                pass
            self._conn = None

    def _examine(self, folder: str) -> int:
        conn = self.connect()
        typ, data = conn.select(mailbox_arg(folder), readonly=True)
        if typ != "OK":
            raise MailError("cannot open folder %r" % folder)
        try:
            return int(data[0])
        except (TypeError, ValueError, IndexError):
            return 0

    # operations ----------------------------------------------------------
    def list_folders(self) -> List[dict]:
        conn = self.connect()
        typ, data = conn.list()
        if typ != "OK":
            raise MailError("LIST failed")
        return parse_list_response(data)

    def search(self, folder: str = "INBOX", from_: Optional[str] = None,
               subject: Optional[str] = None, since: Optional[str] = None,
               unread: Optional[bool] = None, limit: int = 20) -> dict:
        limit = max(1, min(int(limit or 20), MAX_SEARCH_LIMIT))
        tokens, literal = build_search_criteria(from_, subject, since, unread)
        exists = self._examine(folder)
        conn = self.connect()
        if literal is not None:
            conn.literal = literal
        typ, data = conn.uid("SEARCH", *tokens)
        if typ != "OK":
            raise MailError("SEARCH failed")
        uids = [int(x) for x in b" ".join(d for d in data if d).split()]
        total = len(uids)
        chosen = sorted(uids)[-limit:][::-1]  # newest first
        messages = []
        if chosen:
            uid_set = ",".join(str(u) for u in chosen)
            typ, data = conn.uid(
                "FETCH", uid_set,
                "(UID FLAGS RFC822.SIZE BODY.PEEK[HEADER.FIELDS (FROM TO SUBJECT DATE MESSAGE-ID)])")
            if typ != "OK":
                raise MailError("FETCH failed")
            by_uid = {r["uid"]: r for r in parse_fetch_response(data)}
            for uid in chosen:
                rec = by_uid.get(uid)
                if not rec:
                    continue
                hdr = parse_header_block(rec.get("literal") or b"")
                messages.append({
                    "uid": uid,
                    "from": hdr["from"],
                    "to": hdr["to"],
                    "subject": hdr["subject"],
                    "date": hdr["date_iso"] or hdr["date"],
                    "unread": "\\Seen" not in rec["flags"],
                    "flagged": "\\Flagged" in rec["flags"],
                    "size": rec["size"],
                })
        return {"folder": folder, "folder_message_count": exists, "total_matches": total,
                "returned": len(messages), "messages": messages}

    def fetch_raw(self, folder: str, uid: int) -> bytes:
        """RFC 822 bytes of one message (first 5 MB of very large ones). Uses BODY.PEEK."""
        self._examine(folder)
        conn = self.connect()
        typ, data = conn.uid("FETCH", str(int(uid)), "(UID RFC822.SIZE)")
        recs = [r for r in (parse_fetch_response(data) if typ == "OK" else []) if r["uid"] == int(uid)]
        if not recs:
            raise MailError("message uid %s not found in %r" % (uid, folder))
        section = ("BODY.PEEK[]<0.%d>" % PARTIAL_FETCH
                   if (recs[0]["size"] or 0) > MAX_FULL_FETCH else "BODY.PEEK[]")
        typ, data = conn.uid("FETCH", str(int(uid)), "(UID %s)" % section)
        if typ != "OK":
            raise MailError("FETCH failed")
        recs = [r for r in parse_fetch_response(data) if r["uid"] == int(uid) and r["literal"]]
        if not recs:
            raise MailError("message uid %s has no body" % uid)
        return recs[0]["literal"]

    def unread_count(self, folder: str = "INBOX") -> int:
        self._examine(folder)
        typ, data = self.connect().uid("SEARCH", "UNSEEN")
        if typ != "OK":
            raise MailError("SEARCH failed")
        return len(b" ".join(d for d in data if d).split())

    def read(self, folder: str, uid: int, page: int = 1) -> dict:
        self._examine(folder)
        conn = self.connect()
        typ, data = conn.uid("FETCH", str(int(uid)), "(UID FLAGS RFC822.SIZE)")
        recs = parse_fetch_response(data) if typ == "OK" else []
        recs = [r for r in recs if r["uid"] == int(uid)]
        if not recs:
            raise MailError("message uid %s not found in %r" % (uid, folder))
        size = recs[0]["size"] or 0
        truncated = size > MAX_FULL_FETCH
        section = "BODY.PEEK[]<0.%d>" % PARTIAL_FETCH if truncated else "BODY.PEEK[]"
        typ, data = conn.uid("FETCH", str(int(uid)), "(UID FLAGS %s)" % section)
        if typ != "OK":
            raise MailError("FETCH failed")
        recs = [r for r in parse_fetch_response(data) if r["uid"] == int(uid) and r["literal"]]
        if not recs:
            raise MailError("message uid %s has no body" % uid)
        parsed = parse_message(recs[0]["literal"])
        paged = sanitize.page_text(parsed["body"], page=page, page_size=PAGE_SIZE)
        return {
            "folder": folder,
            "uid": int(uid),
            "unread": "\\Seen" not in recs[0]["flags"],
            "headers": parsed["headers"],
            "date": parsed["date_iso"],
            "body_format": parsed["body_format"],
            "body": paged["text"],
            "page": paged["page"],
            "total_pages": paged["total_pages"],
            "total_chars": paged["total_chars"],
            "has_more": paged["has_more"],
            "attachments": parsed["attachments"],
            "invisible_chars_removed": parsed["invisible_chars_removed"],
            "message_truncated": truncated,
        }

    def append_draft(self, msg: EmailMessage, folder: str = "Drafts") -> bool:
        conn = self.connect()
        typ, _ = conn.append(mailbox_arg(folder), "(\\Draft \\Seen)",
                             imaplib.Time2Internaldate(time.time()), msg.as_bytes())
        return typ == "OK"
