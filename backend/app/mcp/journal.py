"""The adapter's record of every draft command it has issued, keyed by the draft key.

The durable receipt lives on the server; this journal only remembers what was sent so a
lost response can be recovered by repeating the same command with the same key.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from app.core.clock import utc_now
from app.core.digests import ASCII_SPACED, canonical_bytes

DraftStatus = Literal["submitted", "committed", "refused"]
DraftOperation = Literal["templates.instantiate", "artifacts.create", "boards.create"]


class DraftKeyReused(Exception):
    """The draft key already names a different command."""


def command_identity(operation: str, arguments: dict[str, Any]) -> str:
    """Return the canonical JSON that identifies one draft command: its operation and body."""
    return canonical_bytes(
        {"operation": operation, "arguments": arguments}, ASCII_SPACED
    ).decode()


@dataclass
class DraftCommand:
    """One draft command: what was sent and, once known, how the API answered."""

    key: str
    operation: DraftOperation
    arguments: dict[str, Any]
    submitted_at: datetime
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
        self._entries: dict[str, DraftCommand] = {}

    def open(
        self, key: str, operation: DraftOperation, arguments: dict[str, Any]
    ) -> DraftCommand:
        """Record a draft command before it is sent, or resume the entry the key names.

        Raises:
            DraftKeyReused: The key names a submitted or committed command of another
                operation or with a different body; a refused command may be reissued
                with new arguments.
        """
        existing = self._entries.get(key)
        if existing is not None and existing.status != "refused":
            if existing.identity != command_identity(operation, arguments):
                raise DraftKeyReused(key)
            existing.attempts += 1
            return existing
        entry = DraftCommand(
            key=key,
            operation=operation,
            arguments=arguments,
            submitted_at=utc_now(),
        )
        self._entries[key] = entry
        return entry

    def commit(self, key: str, receipt: dict[str, Any], *, replayed: bool) -> DraftCommand:
        """Record the receipt the API returned for a draft command."""
        entry = self._entries[key]
        entry.status = "committed"
        entry.receipt = receipt
        entry.replayed = replayed
        entry.refusal = None
        return entry

    def refuse(self, key: str, refusal: dict[str, Any]) -> DraftCommand:
        """Record that the API refused the command, so the key may be reissued."""
        entry = self._entries[key]
        entry.status = "refused"
        entry.refusal = refusal
        return entry

    def get(self, key: str) -> DraftCommand | None:
        """Return the command the key names, if this process issued it."""
        return self._entries.get(key)
