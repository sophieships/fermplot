"""File-specific, explicit decisions about controller clocks outside the upload window."""

from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime, Field

from app.core.digests import sha256_hex
from app.core.layout_profile.grammar_model import GrammarModel
from app.core.layout_profile.refusal import LayoutRefusal
from app.core.strict_timestamp import ParsedTimestamp, TimestampParseError, place_timestamp

CLOCK_REVIEW_REQUIRED = "clock_review_required"
FIRST_YEAR = 2005


class ClockChoice(GrammarModel):
    """An empty replacement explicitly confirms the displayed source dates."""

    sha256: str = Field(pattern="^[0-9a-f]{64}$")
    row: int = Field(ge=1)
    column: int = Field(ge=0)
    recorded_at: AwareDatetime
    uploaded_at: AwareDatetime
    start_at: datetime | None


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
        self,
        data: bytes,
        choice: ClockChoice | None,
        uploaded_at: datetime | None,
        timezone: str | None = None,
    ) -> None:
        self.choice = choice if choice is not None and choice.sha256 == sha256_hex(data) else None
        self.uploaded_at = uploaded_at
        if self.choice is not None and (
            uploaded_at is None or self.choice.uploaded_at < uploaded_at
        ):
            self.uploaded_at = self.choice.uploaded_at
        self.previous: dict[tuple[int, str | None], datetime] = {}
        self.active: set[tuple[int, str | None]] = set()
        self.finished: set[tuple[int, str | None]] = set()
        if self.choice is not None and self.choice.start_at is not None:
            start = self.choice.start_at
            try:
                instant = place_timestamp(
                    start,
                    timezone,
                    raw=start.isoformat(),
                    row_number=self.choice.row,
                    column_name="start",
                )
            except TimestampParseError as exc:
                raise LayoutRefusal(exc.code, exc.rule, exc.context) from exc
            self.choice = self.choice.model_copy(update={"start_at": instant.utc})
        self.report: dict[str, Any] = {}

    def place(
        self, stamp: ParsedTimestamp, row: int, column: int = 0, tag: str | None = None
    ) -> ParsedTimestamp:
        key = column, tag
        choice = self.choice
        previous = self.previous.get(key)
        self.previous[key] = stamp.utc
        uploaded = self.uploaded_at
        if uploaded is None:
            return stamp
        suspect = outside_window(stamp, uploaded)
        if not suspect:
            if key in self.active:
                self.finished.add(key)
                self.active.remove(key)
            return stamp
        if choice is None or (
            row == choice.row and column == choice.column and choice.recorded_at != stamp.utc
        ):
            raise LayoutRefusal(
                CLOCK_REVIEW_REQUIRED,
                "Check the instrument clock before importing.",
                {
                    "row": row,
                    "column": column,
                    "recorded_at": stamp.utc.isoformat(),
                    "uploaded_at": uploaded.isoformat(),
                    "instrument_date": _instrument_time(stamp).date().isoformat(),
                    "previous": previous.isoformat() if previous is not None else None,
                },
            )
        if (
            choice.column != column
            or key in self.finished
            or (stamp.utc.year < FIRST_YEAR) != (choice.recorded_at.year < FIRST_YEAR)
            or key in self.active
            and previous is not None
            and stamp.utc < previous
        ):
            raise LayoutRefusal(
                "clock_reset_repeated",
                "Only one reset in one time column is supported. Split the file at each reset.",
                {"row": row, "column": column},
            )
        self.active.add(key)
        shift = (choice.start_at or choice.recorded_at) - choice.recorded_at
        if not self.report:
            self.report = {
                "clock_review": {
                    **choice.model_dump(mode="json", exclude={"uploaded_at"}),
                    "shift_seconds": shift.total_seconds(),
                }
            }
        if choice.start_at is None:
            return stamp
        try:
            placed = replace(stamp, utc=stamp.utc + shift)
        except OverflowError as exc:
            raise LayoutRefusal(
                "timestamp_calendar_invalid", "The corrected date is out of range.", {"row": row}
            ) from exc
        if outside_window(placed, uploaded):
            raise LayoutRefusal(
                "timestamp_calendar_invalid",
                "The corrected time is outside the upload period. Check the start time.",
                {"row": row, "column": column},
            )
        return placed
