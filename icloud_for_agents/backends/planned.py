"""Placeholders for the backends planned after v0.1.

They exist so the interface is fixed now and a real implementation can drop
in later. Every method raises BackendUnavailable; none returns data.

* EventKit: a small signed macOS helper that asks for Reminders/Notes
  permission and talks to EventKit (Reminders) and, where possible, Notes via
  scripting. Works only on a Mac signed in to the iCloud account.
* iCloud web: an iCloud.com web session (the private APIs the web apps use).
  Fragile, needs 2FA, and is not an Apple-supported interface.
"""

from __future__ import annotations

from .unavailable import UnavailableNotesBackend, UnavailableRemindersBackend

_EVENTKIT = "the macOS EventKit helper is planned and not part of v0.1"
_WEB = "the iCloud.com web-session backend is planned and not part of v0.1"


class EventKitRemindersBackend(UnavailableRemindersBackend):
    def __init__(self) -> None:
        super().__init__("eventkit", _EVENTKIT)


class EventKitNotesBackend(UnavailableNotesBackend):
    def __init__(self) -> None:
        super().__init__("eventkit", _EVENTKIT)


class ICloudWebRemindersBackend(UnavailableRemindersBackend):
    def __init__(self) -> None:
        super().__init__("icloud-web", _WEB)


class ICloudWebNotesBackend(UnavailableNotesBackend):
    def __init__(self) -> None:
        super().__init__("icloud-web", _WEB)
