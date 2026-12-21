"""The adapter's record of every draft command it has issued, keyed by the draft key.

The durable receipt lives on the server; this journal only remembers what was sent so a
lost response can be recovered by repeating the same command with the same key.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any, Literal

from app.core.digests import ASCII_SPACED, canonical_bytes

DraftStatus = Literal["submitted", "committed", "refused"]


class DraftKeyReused(Exception):
    """The draft key already names a different command."""


def command_identity(operation: str, arguments: dict[str, Any]) -> str:
    """Return the canonical JSON that identifies one draft command: its operation and body."""
    return canonical_bytes({"operation": operation, "arguments": arguments}, ASCII_SPACED).decode()


@dataclass
class DraftCommand:
    """One draft command: what was sent and, once known, how the API answered."""

    key: str
    operation: str
    arguments: dict[str, Any]
    status: DraftStatus = "submitted"
    receipt: dict[str, Any] | None = None
    replayed: bool = False
    refusal: dict[str, Any] | None = None
    attempts: int = field(default=1)

    @property
    def identity(self) -> str:
        """Return the canonical body this key was first used with."""
        return command_identity(self.operation, self.arguments)


class CommandJournal:
    """In-memory journal of draft commands for the life of one adapter process."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: dict[str, DraftCommand] = {}

    def open(self, key: str, operation: str, arguments: dict[str, Any]) -> DraftCommand:
        """Record a draft command before it is sent, or resume the entry the key names.

        Raises:
            DraftKeyReused: The key names a submitted or committed command of another
                operation or with a different body; a refused command may be reissued
                with new arguments.
        """
        with self._lock:
            existing = self._entries.get(key)
            if existing is not None and existing.status != "refused":
                if existing.identity != command_identity(operation, arguments):
                    raise DraftKeyReused(key)
                existing.attempts += 1
                return existing
            entry = DraftCommand(key=key, operation=operation, arguments=arguments)
            self._entries[key] = entry
            return entry

    def commit(self, entry: DraftCommand, receipt: dict[str, Any], *, replayed: bool) -> None:
        """Record the API receipt if the command still owns its key."""
        with self._lock:
            if self._entries.get(entry.key) is entry:
                entry.status = "committed"
                entry.receipt = receipt
                entry.replayed = replayed
                entry.refusal = None

    def refuse(self, entry: DraftCommand, refusal: dict[str, Any]) -> bool:
        """Return whether this refusal settled the only attempt and released the key."""
        with self._lock:
            if (
                self._entries.get(entry.key) is not entry
                or entry.attempts != 1
                or entry.receipt is not None
            ):
                return False
            entry.refusal = refusal
            entry.status = "refused"
            return True

    def claim_recovery(self, key: str) -> DraftCommand | None:
        """Reserve a retry of a submitted command before a refusal can release its key."""
        with self._lock:
            entry = self._entries.get(key)
            if entry is not None and entry.status == "submitted":
                entry.attempts += 1
            return entry

    def get(self, key: str) -> DraftCommand | None:
        """Return the command the key names, if this process issued it."""
        with self._lock:
            return self._entries.get(key)
