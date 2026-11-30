"""The one coded refusal raised by every stage of an ambr250 station import."""

from __future__ import annotations

from typing import Any

from app.kernel.refusals import CodedError

ECHO_CHARS = 200


def echo(text: str) -> str:
    """Return uploaded or requested text cut to the length a refusal may repeat."""
    return text[:ECHO_CHARS]


class AmbrRefusal(CodedError, ValueError):
    """An ambr250 station package or option set the adapter will not import.

    Attributes:
        code: Stable machine code, for example ``ambr_channel_setpoint``.
        message: Human-readable reason.
        context: Structured detail naming the members, channels or rows involved.
    """

    def __init__(self, code: str, message: str, context: dict[str, Any] | None = None) -> None:
        super().__init__(message, code=code, context=context)
        self.message = message
