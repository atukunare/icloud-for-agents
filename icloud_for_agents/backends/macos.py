"""Reminders and Notes on macOS through JXA (`osascript -l JavaScript`).

Used when running on a Mac signed in to the iCloud account, with
ICLOUD_REMINDERS_BACKEND=eventkit and/or ICLOUD_NOTES_BACKEND=applescript.
The scripts below are constants. Arguments travel as ONE JSON string in argv
and are parsed inside the script with JSON.parse, so nothing from the agent
is ever interpolated into code.

The first run triggers a macOS Automation prompt ("python3 wants to control
Reminders/Notes"). Until it is allowed, osascript fails with error -1743 and
these backends say so.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from typing import Any, Callable, List, Optional

from .. import sanitize
from .base import BackendUnavailable, NotesBackend, RemindersBackend

TIMEOUT = 60
NOTES_LIMIT = 500
PAGE_SIZE = 8000
_NOTE_ID_RE = re.compile(r"^x-coredata://[A-Za-z0-9\-]{1,64}/(IC)?Note/p\d{1,12}$")

NEEDS_MAC = ("needs the macOS backend: run icloud-for-agents on a Mac signed in to this iCloud "
             "account (Mail and Calendar work everywhere)")
PERMISSION_HELP = (
    "macOS blocked access (Automation permission). Open System Settings > Privacy & Security > "
    "Automation and allow the app running icloud-for-agents (Terminal, or python3 for the "
    "background service) to control %s. Then run `python3 -m icloud_for_agents %s` once in "
    "Terminal to confirm.")

Runner = Callable[..., "subprocess.CompletedProcess"]

REMINDERS_JS = r"""
function run(argv) {
  var a = JSON.parse(argv[0]);
  var app = Application('Reminders');
  function bulk(spec, prop, n) {
    try { var v = spec[prop](); if (v && v.length === n) return v; } catch (e) {}
    var out = []; for (var i = 0; i < n; i++) out.push(null); return out;
  }
  function iso(d) { return d ? d.toISOString() : null; }
  var lists = app.lists();
  if (a.op === 'lists') {
    return JSON.stringify(lists.map(function (l) {
      var count = null;
      try { count = l.reminders.whose({completed: false}).length; } catch (e) {}
      return {name: l.name(), id: l.id(), incomplete: count};
    }));
  }
  var out = [];
  for (var i = 0; i < lists.length; i++) {
    var l = lists[i];
    var lname = l.name();
    if (a.list && lname.toLowerCase() !== String(a.list).toLowerCase()) continue;
    var spec = a.include_completed ? l.reminders : l.reminders.whose({completed: false});
    var ids, n = 0;
    try { ids = spec.id(); n = ids.length; } catch (e) { continue; }
    var names = bulk(spec, 'name', n), due = bulk(spec, 'dueDate', n),
        allday = bulk(spec, 'alldayDueDate', n), pr = bulk(spec, 'priority', n),
        fl = bulk(spec, 'flagged', n), body = bulk(spec, 'body', n),
        done = bulk(spec, 'completed', n), doneAt = bulk(spec, 'completionDate', n);
    for (var j = 0; j < n; j++) {
      out.push({id: ids[j], name: names[j], list: lname,
                due: iso(due[j] || allday[j]), due_all_day: !due[j] && !!allday[j],
                priority: pr[j], flagged: !!fl[j], notes: body[j] ? String(body[j]).slice(0, a.notes_limit) : null,
                completed: !!done[j], completed_at: iso(doneAt[j])});
    }
  }
  return JSON.stringify(out);
}
"""

NOTES_JS = r"""
function run(argv) {
  var a = JSON.parse(argv[0]);
  var app = Application('Notes');
  function iso(d) { return d ? d.toISOString() : null; }
  if (a.op === 'read') {
    var n = app.notes.byId(a.id);
    var folder = null;
    try { folder = n.container().name(); } catch (e) {}
    return JSON.stringify({id: n.id(), name: n.name(), folder: folder,
                           modified: iso(n.modificationDate()), body: n.body()});
  }
  var out = [];
  var accounts = app.accounts();
  for (var i = 0; i < accounts.length; i++) {
    var folders = accounts[i].folders();
    for (var k = 0; k < folders.length; k++) {
      var f = folders[k];
      var fname = f.name();
      if (a.folder) { if (fname.toLowerCase() !== String(a.folder).toLowerCase()) continue; }
      else if (fname === 'Recently Deleted') continue;
      var ids, names, mods;
      try { ids = f.notes.id(); names = f.notes.name(); mods = f.notes.modificationDate(); }
      catch (e) { continue; }
      for (var j = 0; j < ids.length; j++) {
        out.push({id: ids[j], name: names[j], folder: fname, account: accounts[i].name(),
                  modified: iso(mods[j])});
      }
    }
  }
  return JSON.stringify(out);
}
"""


def _default_runner(cmd: List[str], **kw) -> "subprocess.CompletedProcess":
    return subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT)


def clean_obj(obj: Any) -> Any:
    """Strip invisible characters from every string (the output is untrusted)."""
    if isinstance(obj, str):
        return sanitize.clean(obj)
    if isinstance(obj, list):
        return [clean_obj(v) for v in obj]
    if isinstance(obj, dict):
        return {k: clean_obj(v) for k, v in obj.items()}
    return obj


def run_jxa(script: str, args: dict, feature: str, backend: str, cli_hint: str,
            runner: Optional[Runner] = None, platform: Optional[str] = None) -> Any:
    platform = platform or sys.platform
    if platform != "darwin":
        raise BackendUnavailable(feature, backend, NEEDS_MAC)
    runner = runner or _default_runner
    cmd = ["osascript", "-l", "JavaScript", "-e", script, json.dumps(args, ensure_ascii=False)]
    try:
        proc = runner(cmd, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        raise BackendUnavailable(feature, backend, "%s did not answer within %ds" % (feature, TIMEOUT))
    except OSError as exc:
        raise BackendUnavailable(feature, backend, "cannot run osascript: %s" % exc)
    if proc.returncode != 0:
        err = sanitize.clean((proc.stderr or "").strip())[:500]
        if "-1743" in err or "not authorized" in err.lower() or "not allowed" in err.lower():
            raise BackendUnavailable(feature, backend, PERMISSION_HELP % (feature, cli_hint))
        raise BackendUnavailable(feature, backend, "osascript failed: %s" % (err or proc.returncode))
    try:
        return clean_obj(json.loads(proc.stdout or "null"))
    except ValueError:
        raise BackendUnavailable(feature, backend, "unexpected output from osascript")


def _to_tz(value: Optional[str], tz) -> Optional[str]:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return value
    return dt.astimezone(tz or timezone.utc).isoformat()


class MacRemindersBackend(RemindersBackend):
    name = "eventkit"

    def __init__(self, display_tz=None, runner: Optional[Runner] = None,
                 platform: Optional[str] = None) -> None:
        self.display_tz = display_tz
        self.runner = runner
        self.platform = platform

    def _run(self, args: dict):
        return run_jxa(REMINDERS_JS, args, "Reminders", self.name, "reminders",
                       runner=self.runner, platform=self.platform)

    def list_lists(self) -> List[dict]:
        return self._run({"op": "lists"}) or []

    def list_reminders(self, list_name=None, include_completed=False, limit=100) -> dict:
        items = self._run({"op": "reminders", "list": list_name or None,
                           "include_completed": bool(include_completed),
                           "notes_limit": NOTES_LIMIT}) or []
        if list_name and not items:
            names = [l.get("name") for l in self.list_lists()]
            if not any((n or "").lower() == list_name.lower() for n in names):
                raise BackendUnavailable("Reminders", self.name, "no reminders list named %r "
                                         "(available: %s)" % (list_name, ", ".join(names) or "none"))
        for r in items:
            if r.get("due_all_day") and r.get("due"):
                # all-day: keep the calendar date in the display zone
                r["due"] = _to_tz(r["due"], self.display_tz)[:10]
            else:
                r["due"] = _to_tz(r.get("due"), self.display_tz)
            r["completed_at"] = _to_tz(r.get("completed_at"), self.display_tz)
            if isinstance(r.get("notes"), str):
                r["notes"] = r["notes"][:NOTES_LIMIT]
        items.sort(key=lambda r: (r.get("due") is None, r.get("due") or "", r.get("name") or ""))
        limit = max(1, int(limit))
        return {"backend": self.name, "total": len(items), "reminders": items[:limit]}


class MacNotesBackend(NotesBackend):
    name = "applescript"

    def __init__(self, display_tz=None, runner: Optional[Runner] = None,
                 platform: Optional[str] = None) -> None:
        self.display_tz = display_tz
        self.runner = runner
        self.platform = platform

    def _run(self, args: dict):
        return run_jxa(NOTES_JS, args, "Notes", self.name, "notes",
                       runner=self.runner, platform=self.platform)

    def list_notes(self, folder: Optional[str] = None, limit: int = 50) -> List[dict]:
        items = self._run({"op": "list", "folder": folder or None}) or []
        for n in items:
            n["modified"] = _to_tz(n.get("modified"), self.display_tz)
        items.sort(key=lambda n: n.get("modified") or "", reverse=True)
        return items[: max(1, int(limit))]

    def read_note(self, note_id: str, page: int = 1) -> dict:
        if not isinstance(note_id, str) or not _NOTE_ID_RE.match(note_id):
            raise ValueError("invalid note id %r; use an id from notes_list" % note_id)
        from ..mail import html_to_text
        note = self._run({"op": "read", "id": note_id}) or {}
        text = sanitize.clean(html_to_text(note.get("body") or ""))
        paged = sanitize.page_text(text, page=page, page_size=PAGE_SIZE)
        return {
            "id": note.get("id"), "name": note.get("name"), "folder": note.get("folder"),
            "modified": _to_tz(note.get("modified"), self.display_tz),
            "body": paged["text"], "page": paged["page"], "total_pages": paged["total_pages"],
            "total_chars": paged["total_chars"], "has_more": paged["has_more"],
        }
