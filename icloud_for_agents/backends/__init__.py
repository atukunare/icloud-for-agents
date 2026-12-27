"""Pluggable backends for data Apple does not expose over a public protocol.

Mail (IMAP) and Calendar (CalDAV) are standard protocols and live in the
core. Reminders and Notes are different:

* Reminders lists upgraded to the new format (iOS 13+) are not served over
  CalDAV. Only legacy lists still appear there as VTODO collections.
* Notes has no public API at all.

v0.1 ships ``caldav`` (legacy Reminders via VTODO, best effort) and
``none``. ``eventkit`` (a local macOS helper) and ``icloud-web`` (an iCloud.com
web session) are planned and currently raise BackendUnavailable. Nothing in
this package returns made-up data.
"""

from __future__ import annotations

from .base import BackendUnavailable, NotesBackend, RemindersBackend
from .caldav_vtodo import CalDAVRemindersBackend
from .planned import (EventKitNotesBackend, EventKitRemindersBackend, ICloudWebNotesBackend,
                      ICloudWebRemindersBackend)
from .unavailable import UnavailableNotesBackend, UnavailableRemindersBackend

PLANNED = {
    "eventkit": "a macOS EventKit helper (planned, not in v0.1)",
    "icloud-web": "an iCloud.com web session (planned, not in v0.1)",
}

__all__ = [
    "BackendUnavailable", "NotesBackend", "RemindersBackend",
    "CalDAVRemindersBackend", "UnavailableNotesBackend", "UnavailableRemindersBackend",
    "make_reminders_backend", "make_notes_backend", "PLANNED",
]


def make_reminders_backend(name: str, caldav_factory=None, display_tz=None) -> RemindersBackend:
    name = (name or "caldav").lower()
    if name == "caldav":
        return CalDAVRemindersBackend(caldav_factory, display_tz=display_tz)
    if name == "eventkit":
        return EventKitRemindersBackend()
    if name == "icloud-web":
        return ICloudWebRemindersBackend()
    reason = PLANNED.get(name, "unknown backend %r" % name) if name != "none" else "disabled in config"
    return UnavailableRemindersBackend(name, reason)


def make_notes_backend(name: str) -> NotesBackend:
    name = (name or "none").lower()
    if name == "none":
        return UnavailableNotesBackend(
            name, "Apple Notes has no public API; a Notes backend is not included in v0.1")
    if name == "eventkit":
        return EventKitNotesBackend()
    if name == "icloud-web":
        return ICloudWebNotesBackend()
    return UnavailableNotesBackend(name, PLANNED.get(name, "unknown backend %r" % name))
