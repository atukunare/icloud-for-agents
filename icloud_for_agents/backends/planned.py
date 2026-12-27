"""Placeholders for planned backends.

They exist so the interface is fixed now and a real implementation can drop
in later. Every method raises BackendUnavailable; none returns data.

* (The macOS Reminders/Notes backend shipped in v0.3: see macos.py.)
* iCloud web: an iCloud.com web session (the private APIs the web apps use).
  Fragile, needs 2FA, and is not an Apple-supported interface.
"""

from __future__ import annotations

from .unavailable import UnavailableNotesBackend, UnavailableRemindersBackend

_WEB = "the iCloud.com web-session backend is planned and not part of v0.1"


class ICloudWebRemindersBackend(UnavailableRemindersBackend):
    def __init__(self) -> None:
        super().__init__("icloud-web", _WEB)


class ICloudWebNotesBackend(UnavailableNotesBackend):
    def __init__(self) -> None:
        super().__init__("icloud-web", _WEB)
