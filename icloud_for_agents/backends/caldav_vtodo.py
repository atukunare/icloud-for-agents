"""Legacy Reminders through CalDAV VTODO collections (best effort).

Reminders lists that were upgraded in iOS 13 / macOS Catalina or later are
not exposed over CalDAV, so this backend often finds nothing. It reports
that plainly instead of returning an empty list as if it were complete.
"""

from __future__ import annotations

from typing import Callable, Optional

from .. import ics
from .base import BackendUnavailable, RemindersBackend

UPGRADED_NOTE = (
    "Only legacy (non-upgraded) Reminders lists are visible over CalDAV. Lists upgraded "
    "to the new Reminders format (iOS 13+) are not exposed by Apple over any public "
    "protocol, so they are missing here. For all lists, run on a Mac with "
    "ICLOUD_REMINDERS_BACKEND=eventkit (the macOS backend)."
)


class CalDAVRemindersBackend(RemindersBackend):
    name = "caldav"

    def __init__(self, caldav_factory: Optional[Callable] = None, display_tz=None) -> None:
        self._factory = caldav_factory
        self._display_tz = display_tz

    def _client(self):
        if self._factory is None:
            raise BackendUnavailable("Reminders", self.name, "no CalDAV client configured")
        return self._factory()

    def list_lists(self):
        client = self._client()
        lists = [c for c in client.list_calendars() if "VTODO" in c["components"]]
        return lists

    def list_reminders(self, list_name=None, include_completed=False, limit=100):
        client = self._client()
        lists = [c for c in client.list_calendars() if "VTODO" in c["components"]]
        if list_name:
            lists = [c for c in lists if c["name"].lower() == list_name.lower() or c["url"] == list_name]
            if not lists:
                raise BackendUnavailable(
                    "Reminders", self.name,
                    "no legacy CalDAV reminders list named %r. %s" % (list_name, UPGRADED_NOTE))
        items = []
        for lst in lists:
            for _href, data in client.query(lst["url"], "VTODO"):
                for todo in ics.parse_todos(data, self._display_tz):
                    if todo["completed"] and not include_completed:
                        continue
                    todo["list"] = lst["name"]
                    items.append(todo)
        items = ics.strip_sort(items)
        total = len(items)
        return {
            "lists_scanned": [l["name"] for l in lists],
            "total": total,
            "reminders": items[: max(1, int(limit))],
            "note": UPGRADED_NOTE,
        }
