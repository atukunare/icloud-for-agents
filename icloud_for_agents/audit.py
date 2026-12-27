"""Append-only audit log of agent send attempts: ~/.icloud-for-agents/audit.jsonl.

One JSON object per line. Bodies are never written.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Optional

from . import config as config_mod
from . import sanitize


def audit_path() -> Path:
    return config_mod.home_dir() / "audit.jsonl"


class AuditLog:
    def __init__(self, path: Optional[Path] = None,
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> None:
        self.path = Path(path) if path else audit_path()
        self.clock = clock

    def append(self, **record) -> dict:
        record = {"time": self.clock().astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                  **record}
        record.pop("body", None)
        line = sanitize.scrub(json.dumps(record, ensure_ascii=False, sort_keys=True))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(self.path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        return record

    def read(self) -> list:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return out

    def sent_within(self, window: timedelta) -> int:
        cutoff = self.clock() - window
        n = 0
        for rec in self.read():
            if rec.get("result") != "sent":
                continue
            try:
                t = datetime.strptime(rec["time"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            except (KeyError, ValueError):
                continue
            if t >= cutoff:
                n += 1
        return n
