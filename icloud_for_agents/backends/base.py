"""Backend interfaces for Reminders and Notes."""

from __future__ import annotations

from typing import List, Optional


class BackendUnavailable(Exception):
    """The configured backend cannot provide this data. Never fake it."""

    def __init__(self, feature: str, backend: str, reason: str) -> None:
        self.feature = feature
        self.backend = backend
        self.reason = reason
        super().__init__("%s is not available in the %r backend: %s" % (feature, backend, reason))


class RemindersBackend:
    name = "abstract"

    def list_lists(self) -> List[dict]:
        raise NotImplementedError

    def list_reminders(self, list_name: Optional[str] = None,
                       include_completed: bool = False, limit: int = 100) -> dict:
        raise NotImplementedError


class NotesBackend:
    name = "abstract"

    def list_notes(self, folder: Optional[str] = None, limit: int = 50) -> List[dict]:
        raise NotImplementedError

    def read_note(self, note_id: str, page: int = 1) -> dict:
        raise NotImplementedError
