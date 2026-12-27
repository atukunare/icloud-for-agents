"""Local outbox: drafts that only a human can turn into sent mail.

An agent may create a draft. It cannot send one. ``icloud-for-agents approve
<id>`` (run by a person at a terminal) shows the exact message, asks y/N, and
only then sends. Each draft carries a SHA-256 hash of its canonical content;
the hash is checked when the draft is shown and again right before sending,
so a draft cannot change between what the human read and what goes out.
Drafts expire 24 hours after creation.

The hash is an integrity check, not a signature: anything that can write to
the outbox directory can also write a new draft. The protection is that the
human sees the exact content they approve.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import formataddr, formatdate, getaddresses, make_msgid, parseaddr
from pathlib import Path
from typing import Callable, Iterable, List, Optional, Union

from . import config as config_mod
from . import sanitize

DRAFT_TTL = timedelta(hours=24)
MAX_RECIPIENTS = 50
MAX_SUBJECT = 998
MAX_BODY = 500_000
_ID_RE = re.compile(r"^d_[0-9a-f]{16}$")
_ADDR_RE = re.compile(r"^[^@\s<>\",;:()\[\]\\]+@[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+$")

Clock = Callable[[], datetime]


class DraftError(Exception):
    pass


class DraftNotFound(DraftError):
    pass


class DraftExpired(DraftError):
    pass


class DraftIntegrityError(DraftError):
    pass


class DraftAlreadySent(DraftError):
    pass


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def outbox_dir() -> Path:
    return config_mod.home_dir() / "outbox"


def _ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    return path


def _fmt_time(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_time(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _no_newlines(value: str, field: str) -> str:
    if any(c in value for c in "\r\n\x00"):
        raise DraftError("%s must not contain line breaks" % field)
    return value


def normalize_addresses(value: Union[None, str, Iterable[str]], field: str) -> List[str]:
    if value is None or value == "":
        return []
    items = [value] if isinstance(value, str) else list(value)
    out: List[str] = []
    for item in items:
        if not isinstance(item, str):
            raise DraftError("%s must be strings" % field)
        _no_newlines(item, field)
        for name, addr in getaddresses([item]):
            addr = addr.strip()
            if not addr:
                continue
            if not _ADDR_RE.match(addr):
                raise DraftError("invalid email address in %s: %r" % (field, addr))
            out.append(formataddr((name.strip(), addr)) if name.strip() else addr)
    return out


_MSGID_RE = re.compile(r"<[^<>\s]{1,250}>")


def _msgid_header(value: Optional[str], field: str) -> Optional[str]:
    """Keep only well-formed <message-id> tokens (max 20, newest last)."""
    if not value:
        return None
    if not isinstance(value, str):
        raise DraftError("%s must be a string" % field)
    ids = _MSGID_RE.findall(value)
    return " ".join(ids[-20:]) or None


def addr_only(value: str) -> str:
    return parseaddr(value)[1]


def canonical_content(d: dict) -> bytes:
    fields = {k: d[k] for k in ("id", "from", "to", "cc", "subject", "body",
                                "created_at", "expires_at")}
    # Reply headers are part of the hash when present (absent in pre-0.3 drafts,
    # so their hashes stay valid).
    for key in ("in_reply_to", "references"):
        if d.get(key):
            fields[key] = d[key]
    return json.dumps(fields, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def content_hash(d: dict) -> str:
    return hashlib.sha256(canonical_content(d)).hexdigest()


@dataclass
class Draft:
    data: dict

    @property
    def id(self) -> str:
        return self.data["id"]

    @property
    def sha256(self) -> str:
        return self.data["sha256"]

    def public(self) -> dict:
        d = {k: self.data[k] for k in ("id", "from", "to", "cc", "subject", "body",
                                        "created_at", "expires_at", "sha256")}
        d["saved_to_icloud_drafts"] = self.data.get("saved_to_icloud_drafts", False)
        d["status"] = self.data.get("status", "pending")
        for key in ("in_reply_to", "references"):
            if self.data.get(key):
                d[key] = self.data[key]
        return d

    def recipients(self) -> List[str]:
        return [addr_only(a) for a in self.data["to"] + self.data["cc"]]

    def to_mime(self, mailer: str = "icloud-for-agents (human-approved)") -> EmailMessage:
        msg = EmailMessage()
        msg["From"] = self.data["from"]
        msg["To"] = ", ".join(self.data["to"])
        if self.data["cc"]:
            msg["Cc"] = ", ".join(self.data["cc"])
        msg["Subject"] = self.data["subject"]
        msg["Date"] = formatdate(localtime=False)
        domain = addr_only(self.data["from"]).rpartition("@")[2] or None
        msg["Message-ID"] = make_msgid(domain=domain)
        if self.data.get("in_reply_to"):
            msg["In-Reply-To"] = self.data["in_reply_to"]
        if self.data.get("references"):
            msg["References"] = self.data["references"]
        msg["X-Mailer"] = mailer
        msg.set_content(self.data["body"])
        return msg

    def render(self) -> str:
        """The exact message a human approves.

        Invisible and control characters are shown as <U+XXXX> so the
        approver sees everything that will be sent.
        """
        hidden = 0

        def show(value: str) -> str:
            nonlocal hidden
            text, n = sanitize.reveal_invisible(value)
            hidden += n
            return text

        body = "\n".join(show(line) for line in self.data["body"].split("\n"))
        lines = [
            "Draft:    %s" % self.id,
            "From:     %s" % show(self.data["from"]),
            "To:       %s" % show(", ".join(self.data["to"])),
        ]
        if self.data["cc"]:
            lines.append("Cc:       %s" % show(", ".join(self.data["cc"])))
        lines += [
            "Subject:  %s" % show(self.data["subject"]),
        ]
        if self.data.get("in_reply_to"):
            lines.append("Reply to: %s" % show(self.data["in_reply_to"]))
        lines += [
            "Expires:  %s" % self.data["expires_at"],
            "SHA-256:  %s" % self.sha256,
            "-" * 72,
            body,
            "-" * 72,
        ]
        if hidden:
            lines.append("WARNING: %d invisible or control character(s) shown as <U+XXXX> above."
                         % hidden)
        return "\n".join(lines)


class Outbox:
    def __init__(self, directory: Optional[Path] = None, clock: Clock = utcnow) -> None:
        self.dir = Path(directory) if directory else outbox_dir()
        self.clock = clock

    @property
    def sent_dir(self) -> Path:
        return self.dir / "sent"

    def _path(self, draft_id: str) -> Path:
        if not isinstance(draft_id, str) or not _ID_RE.match(draft_id):
            raise DraftNotFound("invalid draft id %r" % draft_id)
        return self.dir / ("%s.json" % draft_id)

    def _write(self, path: Path, data: dict) -> None:
        _ensure_dir(path.parent)
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=2, sort_keys=True)
            os.chmod(tmp, 0o600)
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def create(self, to, subject: str, body: str, from_address: str,
               allowed_from: List[str], cc=None, in_reply_to: Optional[str] = None,
               references: Optional[str] = None) -> Draft:
        to_list = normalize_addresses(to, "to")
        cc_list = normalize_addresses(cc, "cc")
        if not to_list:
            raise DraftError("at least one 'to' recipient is required")
        if len(to_list) + len(cc_list) > MAX_RECIPIENTS:
            raise DraftError("too many recipients (max %d)" % MAX_RECIPIENTS)
        subject = _no_newlines(subject or "", "subject")
        if len(subject) > MAX_SUBJECT:
            raise DraftError("subject too long")
        body = (body or "").replace("\r\n", "\n").replace("\r", "\n")
        if len(body) > MAX_BODY:
            raise DraftError("body too long (max %d characters)" % MAX_BODY)
        from_list = normalize_addresses(from_address, "from_address")
        if len(from_list) != 1:
            raise DraftError("from_address must be exactly one address")
        from_addr = addr_only(from_list[0]).lower()
        allowed = [a.strip().lower() for a in allowed_from if a.strip()]
        if from_addr not in allowed:
            raise DraftError(
                "from_address %s is not in FROM_ADDRESSES (allowed: %s)"
                % (from_addr, ", ".join(allowed) or "none configured"))
        in_reply_to = _msgid_header(in_reply_to, "in_reply_to")
        references = _msgid_header(references, "references")
        now = self.clock().replace(microsecond=0)
        data = {
            "id": "d_" + secrets.token_hex(8),
            "from": from_list[0],
            "to": to_list,
            "cc": cc_list,
            "subject": subject,
            "body": body,
            "created_at": _fmt_time(now),
            "expires_at": _fmt_time(now + DRAFT_TTL),
            "status": "pending",
            "saved_to_icloud_drafts": False,
        }
        if in_reply_to:
            data["in_reply_to"] = in_reply_to
        if references:
            data["references"] = references
        data["sha256"] = content_hash(data)
        self._write(self._path(data["id"]), data)
        return Draft(data)

    def mark(self, draft: Draft, **fields) -> None:
        draft.data.update(fields)
        self._write(self._path(draft.id), draft.data)

    def load(self, draft_id: str, check_expiry: bool = True) -> Draft:
        path = self._path(draft_id)
        if not path.exists():
            if (self.sent_dir / path.name).exists():
                raise DraftAlreadySent("draft %s was already sent" % draft_id)
            raise DraftNotFound("no draft %s" % draft_id)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise DraftIntegrityError("draft %s is unreadable: %s" % (draft_id, exc))
        if data.get("id") != draft_id:
            raise DraftIntegrityError("draft id mismatch")
        try:
            actual = content_hash(data)
        except KeyError as exc:
            raise DraftIntegrityError("draft %s is missing field %s" % (draft_id, exc))
        if actual != data.get("sha256"):
            raise DraftIntegrityError(
                "draft %s was modified after it was created (hash mismatch); refusing" % draft_id)
        try:
            created = _parse_time(data["created_at"])
            expires = _parse_time(data["expires_at"])
        except (KeyError, ValueError):
            raise DraftIntegrityError("draft %s has invalid timestamps" % draft_id)
        if expires - created > DRAFT_TTL:
            raise DraftIntegrityError("draft %s has an expiry longer than 24h" % draft_id)
        if check_expiry and self.clock() >= expires:
            raise DraftExpired("draft %s expired at %s; create a new one" % (draft_id, data["expires_at"]))
        return Draft(data)

    def verify(self, draft_id: str, expected_sha256: str) -> Draft:
        draft = self.load(draft_id)
        if draft.sha256 != expected_sha256:
            raise DraftIntegrityError("draft %s changed since it was shown; refusing" % draft_id)
        return draft

    def mark_sent(self, draft: Draft, smtp_message_id: str, sent_by: str = "human") -> None:
        draft.data["status"] = "sent"
        draft.data["sent_by"] = sent_by
        draft.data["sent_at"] = _fmt_time(self.clock())
        draft.data["message_id"] = smtp_message_id
        _ensure_dir(self.sent_dir)
        self._write(self.sent_dir / ("%s.json" % draft.id), draft.data)
        try:
            os.unlink(self._path(draft.id))
        except FileNotFoundError:
            pass

    def discard(self, draft_id: str) -> None:
        path = self._path(draft_id)
        if not path.exists():
            raise DraftNotFound("no draft %s" % draft_id)
        path.unlink()

    def list(self, include_expired: bool = False) -> List[dict]:
        if not self.dir.exists():
            return []
        out = []
        for path in sorted(self.dir.glob("d_*.json")):
            draft_id = path.stem
            try:
                d = self.load(draft_id, check_expiry=False)
            except DraftError as exc:
                out.append({"id": draft_id, "status": "invalid", "error": str(exc)})
                continue
            item = d.public()
            expired = self.clock() >= _parse_time(d.data["expires_at"])
            item["status"] = "expired" if expired else "pending"
            item.pop("body", None)
            if expired and not include_expired:
                continue
            out.append(item)
        return out
