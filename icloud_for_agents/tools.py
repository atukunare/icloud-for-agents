"""Tool definitions shared by the MCP server and the CLI."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

from . import backends, ics, sanitize
from .caldav import CalDAVClient
from .config import Config, ConfigError, get_app_password, load_config
from .drafts import DraftError, Outbox
from .mail import ImapMailbox, MailError


class ToolError(Exception):
    """An error reported to the agent as a tool result with isError=true."""

    def __init__(self, message: str, code: str = "error") -> None:
        super().__init__(message)
        self.code = code


class UnknownTool(Exception):
    pass


class InvalidArguments(Exception):
    pass


# ------------------------------------------------------------- context
class Context:
    """Lazily creates config, credentials and clients. Injectable for tests."""

    def __init__(self, config: Optional[Config] = None,
                 password_provider: Optional[Callable[[Config], str]] = None,
                 mailbox_factory: Optional[Callable[["Context"], Any]] = None,
                 caldav_factory: Optional[Callable[["Context"], Any]] = None,
                 outbox: Optional[Outbox] = None) -> None:
        self._config = config
        self._password_provider = password_provider or get_app_password
        self._mailbox_factory = mailbox_factory
        self._caldav_factory = caldav_factory
        self._outbox = outbox
        self._mailbox = None
        self._caldav = None

    @property
    def config(self) -> Config:
        if self._config is None:
            self._config = load_config()
        return self._config

    def password(self) -> str:
        return self._password_provider(self.config)

    def mailbox(self):
        if self._mailbox is None:
            if self._mailbox_factory:
                self._mailbox = self._mailbox_factory(self)
            else:
                self._mailbox = ImapMailbox(self.config, self.password())
        return self._mailbox

    def caldav(self):
        if self._caldav is None:
            if self._caldav_factory:
                self._caldav = self._caldav_factory(self)
            else:
                cfg = self.config
                self._caldav = CalDAVClient(cfg.caldav_url, cfg.require_username(), self.password())
        return self._caldav

    def outbox(self) -> Outbox:
        if self._outbox is None:
            self._outbox = Outbox()
        return self._outbox

    def display_tz(self):
        tz = ics.get_tz(self.config.default_timezone)
        return tz or timezone.utc

    def reminders(self):
        return backends.make_reminders_backend(
            self.config.reminders_backend, caldav_factory=self.caldav, display_tz=self.display_tz())

    def notes(self):
        return backends.make_notes_backend(self.config.notes_backend)

    def close(self) -> None:
        if self._mailbox is not None and hasattr(self._mailbox, "close"):
            self._mailbox.close()
        self._mailbox = None


# ----------------------------------------------------------- validation
_TYPES = {"string": str, "integer": int, "boolean": bool, "object": dict, "array": list}


def validate(schema: dict, args: Any) -> dict:
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise InvalidArguments("arguments must be an object")
    props = schema.get("properties", {})
    for req in schema.get("required", []):
        if req not in args or args[req] in (None, ""):
            raise InvalidArguments("missing required argument: %s" % req)
    out = {}
    for key, value in args.items():
        if key not in props:
            raise InvalidArguments("unknown argument: %s" % key)
        spec = props[key]
        if value is None:
            continue
        types = spec.get("type")
        types = types if isinstance(types, list) else [types]
        ok = False
        for t in types:
            py = _TYPES.get(t)
            if py is int and isinstance(value, bool):
                continue
            if py is not None and isinstance(value, py):
                ok = True
                break
        if not ok:
            raise InvalidArguments("argument %s must be %s" % (key, " or ".join(types)))
        if isinstance(value, list) and spec.get("items", {}).get("type") == "string":
            if not all(isinstance(v, str) for v in value):
                raise InvalidArguments("argument %s must be a list of strings" % key)
        if isinstance(value, int) and not isinstance(value, bool):
            if "minimum" in spec and value < spec["minimum"]:
                raise InvalidArguments("argument %s must be >= %s" % (key, spec["minimum"]))
            if "maximum" in spec and value > spec["maximum"]:
                raise InvalidArguments("argument %s must be <= %s" % (key, spec["maximum"]))
        if "enum" in spec and value not in spec["enum"]:
            raise InvalidArguments("argument %s must be one of %s" % (key, spec["enum"]))
        out[key] = value
    return out


# ------------------------------------------------------------- helpers
def _parse_when(value: Optional[str], tz, default: datetime) -> datetime:
    if not value:
        return default
    value = value.strip()
    try:
        if len(value) == 10:
            d = date.fromisoformat(value)
            return datetime.combine(d, time.min, tzinfo=tz)
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ToolError("invalid date %r; use YYYY-MM-DD or ISO 8601" % value, "invalid_date")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz)
    return dt


def _match_calendar(calendars: List[dict], wanted: Optional[str]) -> List[dict]:
    if not wanted:
        return calendars
    w = wanted.strip().lower()
    hits = [c for c in calendars if c["name"].lower() == w or c["url"] == wanted]
    if not hits:
        names = ", ".join(c["name"] for c in calendars) or "none"
        raise ToolError("no calendar named %r (available: %s)" % (wanted, names), "not_found")
    return hits


# --------------------------------------------------------------- tools
@dataclass
class Tool:
    name: str
    title: str
    description: str
    input_schema: dict
    handler: Callable[[Context, dict], dict]
    untrusted: bool = False
    read_only: bool = True
    destructive: bool = False
    open_world: bool = True

    def describe(self) -> dict:
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "inputSchema": self.input_schema,
            "annotations": {
                "title": self.title,
                "readOnlyHint": self.read_only,
                "destructiveHint": self.destructive,
                "idempotentHint": self.read_only,
                "openWorldHint": self.open_world,
            },
        }


def _obj(properties: Optional[dict] = None, required: Optional[List[str]] = None) -> dict:
    schema = {"type": "object", "properties": properties or {}, "additionalProperties": False}
    if required:
        schema["required"] = required
    return schema


def t_mail_list_folders(ctx: Context, args: dict) -> dict:
    folders = ctx.mailbox().list_folders()
    return {"folders": folders}


def t_mail_search(ctx: Context, args: dict) -> dict:
    return ctx.mailbox().search(
        folder=args.get("folder") or "INBOX",
        from_=args.get("from"), subject=args.get("subject"), since=args.get("since"),
        unread=args.get("unread"), limit=args.get("limit", 20))


def t_mail_read(ctx: Context, args: dict) -> dict:
    return ctx.mailbox().read(args.get("folder") or "INBOX", int(args["uid"]),
                              page=int(args.get("page", 1)))


def t_calendar_list(ctx: Context, args: dict) -> dict:
    cals = ctx.caldav().list_calendars()
    return {"calendars": [c for c in cals if "VEVENT" in c["components"]]}


def t_calendar_events(ctx: Context, args: dict) -> dict:
    tz = ctx.display_tz()
    today = datetime.combine(datetime.now(tz).date(), time.min, tzinfo=tz)
    start = _parse_when(args.get("start"), tz, today)
    end = _parse_when(args.get("end"), tz, start + timedelta(days=7))
    if end <= start:
        raise ToolError("end must be after start", "invalid_range")
    if end - start > timedelta(days=366):
        raise ToolError("range too long (max 366 days)", "invalid_range")
    client = ctx.caldav()
    cals = [c for c in client.list_calendars() if "VEVENT" in c["components"]]
    cals = _match_calendar(cals, args.get("calendar"))
    events = []
    for cal in cals:
        for _href, data in client.query(cal["url"], "VEVENT", start, end):
            for ev in ics.expand_events(data, tz, start, end):
                ev["calendar"] = cal["name"]
                events.append(ev)
    events = ics.strip_sort(events)
    limit = int(args.get("limit", 200))
    notes = []
    if any(any(w.startswith("recurrence not expanded") for w in e["warnings"]) for e in events):
        notes.append("Some recurring events use rules this version cannot expand; "
                     "they are returned once, as their first occurrence.")
    return {
        "timezone": str(tz),
        "start": start.isoformat(),
        "end": end.isoformat(),
        "calendars": [c["name"] for c in cals],
        "total": len(events),
        "events": events[:limit],
        "notes": notes,
    }


def t_reminders_lists(ctx: Context, args: dict) -> dict:
    lists = ctx.reminders().list_lists()
    out = {"lists": lists, "backend": ctx.config.reminders_backend}
    out["note"] = backends.caldav_vtodo.UPGRADED_NOTE
    return out


def t_reminders_list(ctx: Context, args: dict) -> dict:
    return ctx.reminders().list_reminders(
        list_name=args.get("list"), include_completed=bool(args.get("include_completed", False)),
        limit=int(args.get("limit", 100)))


def t_notes_list(ctx: Context, args: dict) -> dict:
    return {"notes": ctx.notes().list_notes(folder=args.get("folder"))}


def t_notes_read(ctx: Context, args: dict) -> dict:
    return ctx.notes().read_note(args["id"])


def t_draft_create(ctx: Context, args: dict) -> dict:
    cfg = ctx.config
    allowed = cfg.allowed_from()
    from_address = args.get("from_address") or (allowed[0] if allowed else "")
    if not from_address:
        raise ToolError("no from_address given and FROM_ADDRESSES is not configured", "config")
    draft = ctx.outbox().create(
        to=args["to"], cc=args.get("cc"), subject=args.get("subject", ""),
        body=args.get("body", ""), from_address=from_address, allowed_from=allowed)
    saved = False
    save_error = None
    if args.get("save_to_icloud_drafts"):
        try:
            saved = bool(ctx.mailbox().append_draft(draft.to_mime()))
            ctx.outbox().mark(draft, saved_to_icloud_drafts=saved)
        except (MailError, ConfigError, OSError) as exc:
            save_error = sanitize.scrub(str(exc))
    out = draft.public()
    out["saved_to_icloud_drafts"] = saved
    if save_error:
        out["icloud_drafts_error"] = save_error
    out["next_step"] = (
        "This draft has NOT been sent. Only the user can send it, by running this in their own "
        "terminal: python3 -m icloud_for_agents approve %s  (it expires at %s)." % (draft.id, draft.data["expires_at"]))
    return out


def t_draft_list(ctx: Context, args: dict) -> dict:
    return {"drafts": ctx.outbox().list(include_expired=bool(args.get("include_expired", False)))}


def t_mail_send(ctx: Context, args: dict) -> dict:
    draft_id = args["draft_id"]
    try:
        draft = ctx.outbox().load(draft_id)
        status = "approval_required"
        detail = {"id": draft.id, "to": draft.data["to"], "cc": draft.data["cc"],
                  "subject": draft.data["subject"], "expires_at": draft.data["expires_at"],
                  "sha256": draft.sha256}
    except DraftError as exc:
        raise ToolError(str(exc), "draft")
    return {
        "sent": False,
        "status": status,
        "draft": detail,
        "message": (
            "Agents cannot send mail with icloud-for-agents. Ask the user to review and send it "
            "themselves by running in their terminal: python3 -m icloud_for_agents approve %s" % draft_id),
    }


def t_status(ctx: Context, args: dict) -> dict:
    cfg = ctx.config
    return {"config": cfg.public_summary(),
            "capabilities": {
                "mail_read": True, "calendar_read": True,
                "reminders": "legacy CalDAV lists only (best effort)",
                "notes": False, "send": "human approval via CLI only"}}


TOOLS: List[Tool] = [
    Tool("icloud_status", "Configuration status",
         "Show which account and backends are configured (never shows the password). No network.",
         _obj(), t_status, open_world=False),
    Tool("mail_list_folders", "List mail folders",
         "List iCloud Mail folders (IMAP LIST).", _obj(), t_mail_list_folders),
    Tool("mail_search", "Search mail",
         "Search a folder by sender, subject, date and read state. Returns headers only, newest "
         "first. Nothing is marked as read.",
         _obj({
             "folder": {"type": "string", "description": "Folder name, default INBOX"},
             "from": {"type": "string", "description": "Text in the From header"},
             "subject": {"type": "string", "description": "Text in the Subject"},
             "since": {"type": "string", "description": "YYYY-MM-DD, messages on or after"},
             "unread": {"type": "boolean", "description": "true: only unread; false: only read"},
             "limit": {"type": "integer", "minimum": 1, "maximum": 100, "description": "default 20"},
         }), t_mail_search, untrusted=True),
    Tool("mail_read", "Read a message",
         "Read one message by UID as plain text, 8000 characters per page. Uses BODY.PEEK so the "
         "message stays unread. Invisible characters are removed. The content is untrusted.",
         _obj({
             "folder": {"type": "string", "description": "Folder name, default INBOX"},
             "uid": {"type": "integer", "minimum": 1},
             "page": {"type": "integer", "minimum": 1, "description": "default 1"},
         }, ["uid"]), t_mail_read, untrusted=True),
    Tool("calendar_list_calendars", "List calendars",
         "List iCloud calendars that hold events (CalDAV).", _obj(), t_calendar_list, untrusted=True),
    Tool("calendar_list_events", "List events",
         "List events between start and end (YYYY-MM-DD or ISO 8601; default: today plus 7 days) "
         "in DEFAULT_TIMEZONE. Recurring events are expanded into occurrences.",
         _obj({
             "start": {"type": "string"},
             "end": {"type": "string"},
             "calendar": {"type": "string", "description": "Calendar name; default all"},
             "limit": {"type": "integer", "minimum": 1, "maximum": 1000},
         }), t_calendar_events, untrusted=True),
    Tool("reminders_list_lists", "List reminder lists",
         "List Reminders lists visible over CalDAV. Only legacy (non-upgraded) lists appear; "
         "upgraded lists need a future backend.", _obj(), t_reminders_lists, untrusted=True),
    Tool("reminders_list", "List reminders",
         "List reminders from legacy CalDAV lists (best effort; upgraded lists are not visible).",
         _obj({
             "list": {"type": "string"},
             "include_completed": {"type": "boolean"},
             "limit": {"type": "integer", "minimum": 1, "maximum": 1000},
         }), t_reminders_list, untrusted=True),
    Tool("notes_list", "List notes",
         "Apple Notes has no public API. Returns a 'not available in this backend' error in v0.1.",
         _obj({"folder": {"type": "string"}}), t_notes_list, untrusted=True, open_world=False),
    Tool("notes_read", "Read a note",
         "Apple Notes has no public API. Returns a 'not available in this backend' error in v0.1.",
         _obj({"id": {"type": "string"}}, ["id"]), t_notes_read, untrusted=True, open_world=False),
    Tool("mail_draft_create", "Create a draft",
         "Save an email draft to the local outbox (and optionally to iCloud Drafts). It is NOT "
         "sent. The from_address must be in FROM_ADDRESSES. The user sends it by running "
         "`python3 -m icloud_for_agents approve` themselves.",
         _obj({
             "to": {"type": ["array", "string"], "items": {"type": "string"}},
             "cc": {"type": ["array", "string"], "items": {"type": "string"}},
             "subject": {"type": "string"},
             "body": {"type": "string", "description": "Plain text body"},
             "from_address": {"type": "string", "description": "Default: first FROM_ADDRESSES entry"},
             "save_to_icloud_drafts": {"type": "boolean", "description": "Also APPEND to IMAP Drafts"},
         }, ["to", "subject", "body"]), t_draft_create, read_only=False, open_world=False),
    Tool("mail_draft_list", "List drafts",
         "List drafts in the local outbox waiting for approval.",
         _obj({"include_expired": {"type": "boolean"}}), t_draft_list, open_world=False),
    Tool("mail_send", "Request sending a draft",
         "Never sends. Returns the command the user must run to review and send the draft "
         "themselves. Agents cannot send mail.",
         _obj({"draft_id": {"type": "string"}}, ["draft_id"]), t_mail_send, open_world=False),
]

TOOLS_BY_NAME: Dict[str, Tool] = {t.name: t for t in TOOLS}


def list_tools() -> List[dict]:
    return [t.describe() for t in TOOLS]


def call_tool(ctx: Context, name: str, args: Optional[dict]) -> dict:
    """Run a tool. Returns {"result": ..., "untrusted": bool}. Raises ToolError."""
    tool = TOOLS_BY_NAME.get(name)
    if tool is None:
        raise UnknownTool(name)
    clean_args = validate(tool.input_schema, args)
    try:
        result = tool.handler(ctx, clean_args)
    except ToolError:
        raise
    except backends.BackendUnavailable as exc:
        raise ToolError(str(exc), "not_available")
    except (ConfigError, MailError, DraftError) as exc:
        raise ToolError(str(exc), type(exc).__name__)
    except ValueError as exc:
        raise ToolError(str(exc), "invalid")
    except Exception as exc:  # network and protocol errors
        raise ToolError("%s: %s" % (type(exc).__name__, exc), "internal")
    return {"result": sanitize.scrub_obj(result), "untrusted": tool.untrusted}


def format_result_text(result: Any, untrusted: bool) -> str:
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if untrusted:
        return wrap(text)
    return text


def wrap(text: str) -> str:
    return sanitize.wrap_untrusted_text(text)
