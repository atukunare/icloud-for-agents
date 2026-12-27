"""Backends that always say clearly that they cannot provide data."""

from __future__ import annotations

from typing import Optional

from .base import BackendUnavailable, NotesBackend, RemindersBackend


class UnavailableRemindersBackend(RemindersBackend):
    def __init__(self, name: str, reason: str) -> None:
        self.name = name
        self.reason = reason

    def list_lists(self):
        raise BackendUnavailable("Reminders", self.name, self.reason)

    def list_reminders(self, list_name: Optional[str] = None, include_completed: bool = False,
                       limit: int = 100):
        raise BackendUnavailable("Reminders", self.name, self.reason)


class UnavailableNotesBackend(NotesBackend):
    def __init__(self, name: str, reason: str) -> None:
        self.name = name
        self.reason = reason

    def list_notes(self, folder: Optional[str] = None, limit: int = 50):
        raise BackendUnavailable("Notes", self.name, self.reason)

    def read_note(self, note_id: str, page: int = 1):
        raise BackendUnavailable("Notes", self.name, self.reason)
