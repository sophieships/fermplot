"""The one coded refusal raised by every stage of an ambr250 station import."""

from __future__ import annotations

from typing import Any


class AmbrRefusal(ValueError):
    """An ambr250 station package or option set the adapter will not import.

    Attributes:
        code: Stable machine code, for example ``ambr_channel_setpoint``.
        message: Human-readable reason.
        context: Structured detail naming the members, channels or rows involved.
    """

    def __init__(self, code: str, message: str, context: dict[str, Any] | None = None) -> None:
        self.code = code
        self.message = message
        self.context = context or {}
        super().__init__(message)
