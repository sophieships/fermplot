"""Refusal raised for a run discovery filter value."""

from app.kernel.refusals import Refusal, RefusalKind


class InvalidRunFilter(Refusal):
    """A run discovery filter value was refused; the message is the caller-facing detail."""

    def __init__(self, message: str) -> None:
        super().__init__(RefusalKind.INVALID, text=message)
