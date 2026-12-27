"""Pluggable backends for data Apple does not expose over a public protocol.

Mail (IMAP) and Calendar (CalDAV) are standard protocols and live in the
core. Reminders and Notes are different:

* Reminders lists upgraded to the new format (iOS 13+) are not served over
  CalDAV. Only legacy lists still appear there as VTODO collections.
* Notes has no public API at all.

Backends:

* Reminders: ``eventkit`` (macOS, through JXA/osascript; all lists),
  ``caldav`` (legacy lists only, best effort, works anywhere), ``none``.
* Notes: ``applescript`` (macOS, through JXA/osascript), ``none``.

On Linux the macOS backends raise a clear "needs the macOS backend" error.
``icloud-web`` is planned and raises BackendUnavailable. Nothing in this
package returns made-up data.
"""

from __future__ import annotations

from .base import BackendUnavailable, NotesBackend, RemindersBackend
from .caldav_vtodo import CalDAVRemindersBackend
from .macos import NEEDS_MAC, MacNotesBackend, MacRemindersBackend
from .planned import ICloudWebNotesBackend, ICloudWebRemindersBackend
from .unavailable import UnavailableNotesBackend, UnavailableRemindersBackend

PLANNED = {
    "icloud-web": "an iCloud.com web session (planned)",
}
MAC_REMINDERS = ("eventkit", "macos", "jxa")
MAC_NOTES = ("applescript", "macos", "jxa")

__all__ = [
    "BackendUnavailable", "NotesBackend", "RemindersBackend",
    "CalDAVRemindersBackend", "MacRemindersBackend", "MacNotesBackend", "UnavailableNotesBackend", "UnavailableRemindersBackend",
    "make_reminders_backend", "make_notes_backend", "PLANNED", "NEEDS_MAC",
]


def make_reminders_backend(name: str, caldav_factory=None, display_tz=None,
                           runner=None, platform=None) -> RemindersBackend:
    name = (name or "caldav").lower()
    if name == "caldav":
        return CalDAVRemindersBackend(caldav_factory, display_tz=display_tz)
    if name in MAC_REMINDERS:
        return MacRemindersBackend(display_tz=display_tz, runner=runner, platform=platform)
    if name == "icloud-web":
        return ICloudWebRemindersBackend()
    reason = PLANNED.get(name, "unknown backend %r" % name) if name != "none" else "disabled in config"
    return UnavailableRemindersBackend(name, reason)


def make_notes_backend(name: str, display_tz=None, runner=None, platform=None) -> NotesBackend:
    name = (name or "none").lower()
    if name == "none":
        return UnavailableNotesBackend(
            name, "Notes needs the macOS backend: set ICLOUD_NOTES_BACKEND=applescript and run "
            "icloud-for-agents on a Mac signed in to this iCloud account (Apple Notes has no "
            "network API; Mail and Calendar work everywhere)")
    if name in MAC_NOTES:
        return MacNotesBackend(display_tz=display_tz, runner=runner, platform=platform)
    if name == "icloud-web":
        return ICloudWebNotesBackend()
    return UnavailableNotesBackend(name, PLANNED.get(name, "unknown backend %r" % name))
