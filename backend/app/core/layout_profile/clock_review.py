"""File-specific, explicit decisions about controller clocks outside the upload window."""

from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime, Field

from app.core.digests import sha256_hex
from app.core.layout_profile.grammar_model import GrammarModel
from app.core.layout_profile.refusal import LayoutRefusal
from app.core.strict_timestamp import ParsedTimestamp

CLOCK_REVIEW_REQUIRED = "clock_review_required"
FIRST_YEAR = 2005


class ClockChoice(GrammarModel):
    """An empty replacement explicitly confirms the displayed source dates."""

    sha256: str = Field(pattern="^[0-9a-f]{64}$")
    row: int = Field(ge=1)
    recorded_at: AwareDatetime
    start_at: AwareDatetime | None


def _instrument_time(stamp: ParsedTimestamp) -> datetime:
    if stamp.timezone is not None:
        return stamp.utc.astimezone(ZoneInfo(stamp.timezone))
    offset = datetime.fromisoformat("2000-01-01T00:00:00" + (stamp.source_offset or "+00:00"))
    return stamp.utc.astimezone(offset.tzinfo)


def outside_window(stamp: ParsedTimestamp, uploaded_at: datetime) -> bool:
    """Check the instrument's calendar year and the actual instant against the upload."""
    if stamp.utc > uploaded_at + timedelta(days=1):
        return True
    if stamp.utc.year not in {FIRST_YEAR - 1, FIRST_YEAR}:
        return stamp.utc.year < FIRST_YEAR
    return _instrument_time(stamp).year < FIRST_YEAR


class RecordingClock:
    """Apply one elapsed offset from the reviewed row, before clock and origin checks."""

    def __init__(
        self, data: bytes, choice: ClockChoice | None, uploaded_at: datetime | None
    ) -> None:
        self.choice = choice if choice is not None and choice.sha256 == sha256_hex(data) else None
        self.uploaded_at = uploaded_at
        self.previous: datetime | None = None
        self.shift: timedelta | None = None
        self.report: dict[str, Any] = {}

    def place(self, stamp: ParsedTimestamp, row: int) -> ParsedTimestamp:
        choice = self.choice
        anchor = choice is not None and choice.row == row
        if self.shift is None and (
            anchor or (self.uploaded_at is not None and outside_window(stamp, self.uploaded_at))
        ):
            if choice is None or choice.row != row or choice.recorded_at != stamp.utc:
                raise LayoutRefusal(
                    CLOCK_REVIEW_REQUIRED,
                    "Check the instrument clock before importing.",
                    {
                        "row": row,
                        "recorded_at": stamp.utc.isoformat(),
                        "instrument_date": _instrument_time(stamp).date().isoformat(),
                        "previous": self.previous.isoformat()
                        if self.previous is not None
                        else None,
                    },
                )
            self.shift = (choice.start_at or stamp.utc) - stamp.utc
            self.report = {
                "clock_review": {
                    **choice.model_dump(mode="json"),
                    "shift_seconds": self.shift.total_seconds(),
                }
            }
        self.previous = stamp.utc
        if self.shift is None or self.shift == timedelta(0):
            return stamp
        try:
            return replace(stamp, utc=stamp.utc + self.shift)
        except OverflowError as exc:
            raise LayoutRefusal(
                "timestamp_calendar_invalid", "The corrected date is out of range.", {"row": row}
            ) from exc
