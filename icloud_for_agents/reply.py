"""Build a reply draft from an original message (pure functions, no network)."""

from __future__ import annotations

import email
import re
from email import policy
from email.utils import formataddr, getaddresses
from typing import Iterable, List, Optional

from . import sanitize
from .mail import _header, parse_message

QUOTE_LIMIT = 2000
_RE_PREFIX = re.compile(r"^\s*(re|aw|sv|antw|回复|답장)\s*(\[\d+\])?\s*[:：]", re.IGNORECASE)
_MSGID_RE = re.compile(r"<[^<>\s]{1,250}>")


class ReplyError(ValueError):
    pass


def reply_subject(subject: str) -> str:
    subject = sanitize.clean(subject or "").replace("\r", " ").replace("\n", " ").strip()
    if _RE_PREFIX.match(subject):
        return subject
    return ("Re: " + subject) if subject else "Re:"


def quote_body(text: str, limit: int = QUOTE_LIMIT) -> str:
    text = sanitize.clean(text or "").replace("\r\n", "\n").strip()
    truncated = len(text) > limit
    text = text[:limit]
    lines = ["> " + line if line else ">" for line in text.split("\n")]
    if truncated:
        lines.append("> [...]")
    return "\n".join(lines)


def _addresses(values: Iterable[str]) -> List[tuple]:
    out = []
    for name, addr in getaddresses([v for v in values if v]):
        addr = sanitize.clean(addr).strip()
        if "@" in addr:
            out.append((sanitize.clean(name).strip(), addr))
    return out


def _fmt(pair: tuple) -> str:
    name, addr = pair
    name = name.replace("\r", " ").replace("\n", " ")
    return formataddr((name, addr)) if name else addr


def _msgids(value: str) -> List[str]:
    return _MSGID_RE.findall(value or "")


def build_reply(raw: bytes, body: str, own_addresses: List[str],
                from_address: Optional[str] = None, reply_all: bool = False) -> dict:
    """Return the fields for Outbox.create(): to, cc, subject, body, from_address,
    in_reply_to, references."""
    if not own_addresses:
        raise ReplyError("FROM_ADDRESSES is not configured")
    msg = email.message_from_bytes(raw or b"", policy=policy.default)
    own = {a.strip().lower() for a in own_addresses if a.strip()}

    frm = _addresses([_header(msg, "From")])
    reply_to = _addresses([_header(msg, "Reply-To")])
    to_hdr = _addresses([_header(msg, "To")])
    cc_hdr = _addresses([_header(msg, "Cc")])

    # From: explicit, else the own address the original was sent to, else the first one.
    if not from_address:
        for _name, addr in to_hdr + cc_hdr:
            if addr.lower() in own:
                from_address = next(a for a in own_addresses if a.strip().lower() == addr.lower())
                break
    if not from_address:
        from_address = own_addresses[0]

    sender_is_me = bool(frm) and frm[0][1].lower() in own
    if sender_is_me:
        # Replying to our own sent message: go to its original recipients.
        targets = [p for p in to_hdr if p[1].lower() not in own] or to_hdr
    else:
        targets = reply_to or frm
    if not targets:
        raise ReplyError("the original message has no From or Reply-To address to reply to")

    seen = set()
    to_list = []
    for p in targets:
        if p[1].lower() not in seen:
            seen.add(p[1].lower())
            to_list.append(_fmt(p))
    cc_list = []
    if reply_all:
        for p in to_hdr + cc_hdr + ([] if sender_is_me else frm):
            key = p[1].lower()
            if key in own or key in seen:
                continue
            seen.add(key)
            cc_list.append(_fmt(p))

    parsed = parse_message(raw)
    original_id = (_msgids(_header(msg, "Message-ID")) or [None])[0]
    refs = _msgids(_header(msg, "References"))
    if not refs:
        refs = _msgids(_header(msg, "In-Reply-To"))
    if original_id and original_id not in refs:
        refs.append(original_id)
    refs = refs[-20:]

    who = parsed["headers"].get("from") or "the sender"
    when = parsed["headers"].get("date") or ""
    intro = ("On %s, %s wrote:" % (when, who)) if when else ("%s wrote:" % who)
    intro = intro.replace("\r", " ").replace("\n", " ")
    full_body = (body or "").rstrip("\n") + "\n\n" + intro + "\n" + quote_body(parsed["body"])

    return {
        "to": to_list,
        "cc": cc_list,
        "subject": reply_subject(parsed["headers"].get("subject", "")),
        "body": full_body,
        "from_address": from_address,
        "in_reply_to": original_id,
        "references": " ".join(refs) or None,
    }
