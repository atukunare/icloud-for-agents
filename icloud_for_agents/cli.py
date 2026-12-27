"""Command line: `python -m icloud_for_agents <command> [--json]`.

Agent-facing commands mirror the MCP tools. `approve` is for humans only:
it needs an interactive terminal, shows the exact message, and asks y/N.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Callable, List, Optional, TextIO

from . import __version__, sanitize
from .config import ConfigError, check_permissions, config_path, password_source
from .drafts import DraftError, addr_only
from .smtp_send import SendError, send_message
from .tools import Context, InvalidArguments, ToolError, UnknownTool, call_tool, format_result_text, list_tools


def _add_json(p: argparse.ArgumentParser) -> None:
    p.add_argument("--json", action="store_true", help="machine-readable JSON output")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="icloud-for-agents",
        description="iCloud Mail, Calendar and Reminders for AI agents (read-first, human-approved send).")
    parser.add_argument("--version", action="version", version="icloud-for-agents %s" % __version__)
    sub = parser.add_subparsers(dest="command", metavar="<command>")

    sub.add_parser("setup", help="first-run setup: enter Apple ID and app-specific password")
    sub.add_parser("serve", help="run the MCP server on stdio")
    p = sub.add_parser("tools", help="print the MCP tool list"); _add_json(p)
    p = sub.add_parser("status", help="show configuration (never the password)"); _add_json(p)
    p = sub.add_parser("doctor", help="check config file permissions and password source"); _add_json(p)

    p = sub.add_parser("folders", help="list mail folders"); _add_json(p)
    p = sub.add_parser("search", help="search mail (headers only)"); _add_json(p)
    p.add_argument("--folder", default="INBOX")
    p.add_argument("--from", dest="from_")
    p.add_argument("--subject")
    p.add_argument("--since", help="YYYY-MM-DD")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--unread", action="store_true", default=None)
    g.add_argument("--read", dest="unread", action="store_false")
    p.add_argument("--limit", type=int, default=20)
    p = sub.add_parser("read", help="read a message as text (does not mark it read)"); _add_json(p)
    p.add_argument("uid", type=int)
    p.add_argument("--folder", default="INBOX")
    p.add_argument("--page", type=int, default=1)

    p = sub.add_parser("calendars", help="list calendars"); _add_json(p)
    p = sub.add_parser("events", help="list events in a time range"); _add_json(p)
    p.add_argument("--start"); p.add_argument("--end"); p.add_argument("--calendar")
    p.add_argument("--limit", type=int)

    p = sub.add_parser("reminder-lists", help="list legacy CalDAV reminder lists"); _add_json(p)
    p = sub.add_parser("reminders", help="list reminders (legacy CalDAV lists)"); _add_json(p)
    p.add_argument("--list", dest="list_name")
    p.add_argument("--include-completed", action="store_true")
    p.add_argument("--limit", type=int)
    p = sub.add_parser("notes", help="list notes (not available in v0.1)"); _add_json(p)

    p = sub.add_parser("draft", help="create a draft in the local outbox (does not send)"); _add_json(p)
    p.add_argument("--to", action="append", required=True)
    p.add_argument("--cc", action="append")
    p.add_argument("--subject", required=True)
    p.add_argument("--body", help="body text; use --body-file - to read stdin")
    p.add_argument("--body-file")
    p.add_argument("--from", dest="from_address")
    p.add_argument("--save-to-icloud-drafts", action="store_true")
    p = sub.add_parser("drafts", help="list pending drafts"); _add_json(p)
    p.add_argument("--include-expired", action="store_true")
    p = sub.add_parser("send", help="agents: explains that only a human can send"); _add_json(p)
    p.add_argument("draft_id")

    p = sub.add_parser("approve", help="HUMAN ONLY: review a draft and send it (no id: pick from pending)")
    p.add_argument("draft_id", nargs="?")
    p = sub.add_parser("discard", help="delete a pending draft")
    p.add_argument("draft_id")
    return parser


def _tool_args(ns: argparse.Namespace) -> tuple:
    c = ns.command
    if c == "folders":
        return "mail_list_folders", {}
    if c == "search":
        return "mail_search", {"folder": ns.folder, "from": ns.from_, "subject": ns.subject,
                               "since": ns.since, "unread": ns.unread, "limit": ns.limit}
    if c == "read":
        return "mail_read", {"uid": ns.uid, "folder": ns.folder, "page": ns.page}
    if c == "calendars":
        return "calendar_list_calendars", {}
    if c == "events":
        return "calendar_list_events", {"start": ns.start, "end": ns.end,
                                        "calendar": ns.calendar, "limit": ns.limit}
    if c == "reminder-lists":
        return "reminders_list_lists", {}
    if c == "reminders":
        return "reminders_list", {"list": ns.list_name, "include_completed": ns.include_completed,
                                  "limit": ns.limit}
    if c == "notes":
        return "notes_list", {}
    if c == "drafts":
        return "mail_draft_list", {"include_expired": ns.include_expired}
    if c == "send":
        return "mail_send", {"draft_id": ns.draft_id}
    if c == "status":
        return "icloud_status", {}
    raise ValueError(c)


def _read_body(ns: argparse.Namespace, stdin: TextIO) -> str:
    if ns.body_file == "-":
        return stdin.read()
    if ns.body_file:
        with open(ns.body_file, encoding="utf-8") as fh:
            return fh.read()
    return ns.body or ""


def _emit(stdout: TextIO, as_json: bool, ok: bool, payload, untrusted: bool = False) -> None:
    if as_json:
        doc = {"ok": ok}
        if untrusted:
            doc["untrusted_content_notice"] = sanitize.UNTRUSTED_NOTICE
        doc["result" if ok else "error"] = payload
        stdout.write(sanitize.scrub(json.dumps(doc, ensure_ascii=False, indent=2)) + "\n")
    elif ok:
        stdout.write(sanitize.scrub(format_result_text(payload, untrusted)) + "\n")
    else:
        stdout.write(sanitize.scrub("error: %s" % payload.get("message", payload)) + "\n")


def _run_tool(ctx: Context, name: str, args: dict, as_json: bool, stdout: TextIO) -> int:
    args = {k: v for k, v in args.items() if v is not None}
    try:
        out = call_tool(ctx, name, args)
    except ToolError as exc:
        _emit(stdout, as_json, False, {"code": exc.code, "message": sanitize.scrub(str(exc))})
        return 1
    except (InvalidArguments, UnknownTool) as exc:
        _emit(stdout, as_json, False, {"code": "invalid_arguments", "message": str(exc)})
        return 2
    _emit(stdout, as_json, True, out["result"], out["untrusted"])
    return 0


def _doctor(ctx: Context, as_json: bool, stdout: TextIO) -> int:
    checks = []
    path = config_path()
    if path.exists():
        try:
            check_permissions(path)
            checks.append({"check": "config file permissions", "ok": True, "detail": str(path)})
        except ConfigError as exc:
            checks.append({"check": "config file permissions", "ok": False, "detail": str(exc)})
    else:
        checks.append({"check": "config file", "ok": False, "detail": "%s not found" % path})
    try:
        cfg = ctx.config
        checks.append({"check": "ICLOUD_USERNAME", "ok": bool(cfg.username),
                       "detail": cfg.username or "not set"})
        src = password_source(cfg)
        checks.append({"check": "app-specific password", "ok": src not in ("missing",) and
                       not src.startswith("unknown"), "detail": src})
        checks.append({"check": "FROM_ADDRESSES", "ok": bool(cfg.allowed_from()),
                       "detail": ", ".join(cfg.allowed_from()) or "none"})
        checks.append({"check": "DEFAULT_TIMEZONE", "ok": ctx.display_tz() is not None,
                       "detail": cfg.default_timezone})
    except ConfigError as exc:
        checks.append({"check": "config", "ok": False, "detail": str(exc)})
    ok = all(c["ok"] for c in checks)
    if as_json:
        _emit(stdout, True, True, {"healthy": ok, "checks": checks})
    else:
        for c in checks:
            stdout.write("[%s] %s: %s\n" % ("ok" if c["ok"] else "!!", c["check"], c["detail"]))
        stdout.write("No network checks are made by doctor.\n")
    return 0 if ok else 1


def approve(ctx: Context, draft_id: str, stdin: TextIO, stdout: TextIO,
            input_fn: Callable[[str], str], isatty: Callable[[TextIO], bool],
            sender: Callable = send_message) -> int:
    """Human-only send. Requires a TTY, shows the exact message, asks y/N."""
    if not (isatty(stdin) and isatty(stdout)):
        stdout.write("approve must be run by a person in an interactive terminal. "
                     "Refusing to send without a TTY.\n")
        return 2
    outbox = ctx.outbox()
    if not draft_id:
        pending = [d for d in outbox.list() if d.get("status") == "pending"]
        if not pending:
            stdout.write("No drafts are waiting for approval.\n")
            return 1
        if len(pending) == 1:
            draft_id = pending[0]["id"]
        else:
            for i, d in enumerate(pending, 1):
                stdout.write("%d) %s  to %s  \"%s\"\n" % (
                    i, d["id"], ", ".join(d.get("to") or []), sanitize.reveal_invisible(d.get("subject", ""))[0]))
            try:
                choice = input_fn("Which draft? [1-%d] " % len(pending)).strip()
            except EOFError:
                choice = ""
            if not choice.isdigit() or not 1 <= int(choice) <= len(pending):
                stdout.write("Not sent.\n")
                return 1
            draft_id = pending[int(choice) - 1]["id"]
    try:
        draft = outbox.load(draft_id)
    except DraftError as exc:
        stdout.write("error: %s\n" % exc)
        return 1
    try:
        cfg = ctx.config
        if not cfg.is_allowed_from(addr_only(draft.data["from"])):
            stdout.write("error: From address %s is not in FROM_ADDRESSES; refusing.\n"
                         % draft.data["from"])
            return 1
    except ConfigError as exc:
        stdout.write("error: %s\n" % exc)
        return 1
    shown_hash = draft.sha256
    stdout.write(draft.render() + "\n")
    stdout.flush()
    try:
        answer = input_fn("Send this message now? [y/N] ")
    except EOFError:
        answer = ""
    if answer.strip().lower() not in ("y", "yes"):
        stdout.write("Not sent.\n")
        return 1
    try:
        draft = outbox.verify(draft_id, shown_hash)  # re-check hash and expiry
        password = ctx.password()
        message_id = sender(cfg, password, draft.to_mime(), addr_only(draft.data["from"]),
                            draft.recipients())
        outbox.mark_sent(draft, message_id)
    except (DraftError, ConfigError, SendError) as exc:
        stdout.write(sanitize.scrub("error: %s\nNot sent.\n" % exc))
        return 1
    stdout.write("Sent. Message-ID: %s\n" % message_id)
    return 0


def main(argv: Optional[List[str]] = None, ctx: Optional[Context] = None,
         stdin: Optional[TextIO] = None, stdout: Optional[TextIO] = None,
         input_fn: Optional[Callable[[str], str]] = None,
         isatty: Optional[Callable[[TextIO], bool]] = None,
         sender: Callable = send_message) -> int:
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    parser = build_parser()
    ns = parser.parse_args(argv)
    if not ns.command:
        parser.print_help(stdout)
        return 2
    if ns.command == "setup":
        from .setup_wizard import run_setup
        return run_setup(stdout=stdout)
    if ns.command == "serve":
        from .server import main as serve_main
        return serve_main()
    ctx = ctx or Context()
    as_json = getattr(ns, "json", False)
    try:
        if ns.command == "tools":
            tools = list_tools()
            if as_json:
                _emit(stdout, True, True, {"tools": tools})
            else:
                for t in tools:
                    stdout.write("%-24s %s\n" % (t["name"], t["description"]))
            return 0
        if ns.command == "doctor":
            return _doctor(ctx, as_json, stdout)
        if ns.command == "approve":
            return approve(ctx, ns.draft_id, stdin, stdout,
                           input_fn or input, isatty or (lambda s: hasattr(s, "isatty") and s.isatty()),
                           sender)
        if ns.command == "discard":
            try:
                ctx.outbox().discard(ns.draft_id)
            except DraftError as exc:
                stdout.write("error: %s\n" % exc)
                return 1
            stdout.write("Discarded %s\n" % ns.draft_id)
            return 0
        if ns.command == "draft":
            args = {"to": ns.to, "cc": ns.cc, "subject": ns.subject, "body": _read_body(ns, stdin),
                    "from_address": ns.from_address,
                    "save_to_icloud_drafts": ns.save_to_icloud_drafts or None}
            rc = _run_tool(ctx, "mail_draft_create", args, as_json, stdout)
            if rc == 0 and not as_json:
                stdout.write("\nTo review and send it, run:  python3 -m icloud_for_agents approve\n")
            return rc
        name, args = _tool_args(ns)
        return _run_tool(ctx, name, args, as_json, stdout)
    except ConfigError as exc:
        _emit(stdout, as_json, False, {"code": "config", "message": str(exc)})
        return 1
    finally:
        ctx.close()
