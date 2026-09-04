"""The duplicate-timestamp rule shared by parsing, validation, and the read path.

One rule spans three places, so its code string, its rejection, and its warning
flag live together: a timestamp-shaped source that repeats an instant for one
metric column is rejected before any row is staged, while a ``Time (h)`` source
that repeats a relative time keeps both rows and marks them. See
``docs/contracts/source-interpretation.md``, "Duplicate timestamp amendment
(2026-09-04)".
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime
from typing import Any, Protocol

from app.core.quality import ValidationFlag, build_validation_flag

DUPLICATE_TIMESTAMP_CODE = "duplicate_timestamp"


class RelativeTimeRow(Protocol):
    """The two fields the relative-duplicate grouping reads off a normalized row."""

    time_hours: float | None
    ts_utc: datetime | None


class DuplicateTimestampError(ValueError):
    """Raised when one metric column reports two values at one source instant.

    Timestamp-shaped sources name a physical instant, so a repeated instant for one
    column is an export defect rather than a second observation. The column, the
    instant, and both source rows travel with the error so the ingestion job can name
    them without reopening the file.
    """

    code = DUPLICATE_TIMESTAMP_CODE

    def __init__(
        self,
        *,
        column_name: str,
        ts_utc: datetime,
        first_row_index: int,
        second_row_index: int,
    ) -> None:
        self.column_name = column_name
        self.ts_utc = ts_utc
        self.first_row_index = first_row_index
        self.second_row_index = second_row_index
        super().__init__(
            f"Column {column_name!r} reports two values at {ts_utc.isoformat()}: "
            # One-based to match how a spreadsheet counts data rows.
            f"rows {first_row_index + 1} and {second_row_index + 1}"
        )

    @property
    def context(self) -> dict[str, Any]:
        """Row and column detail for the ingestion job's structured error record."""
        return {
            "column": self.column_name,
            "ts_utc": self.ts_utc.isoformat(),
            "row_indexes": [self.first_row_index, self.second_row_index],
            "rows": [self.first_row_index + 1, self.second_row_index + 1],
        }


def duplicate_relative_time_groups(
    rows: Sequence[RelativeTimeRow],
) -> list[list[RelativeTimeRow]]:
    """Group rows of one metric that repeat a relative time with no physical anchor.

    Rows carrying ``ts_utc`` are excluded: a repeated instant is rejected at parse time
    and refused by the curated partial unique index, so only relative sources reach
    here with a repeat.
    """
    by_time: dict[float, list[RelativeTimeRow]] = defaultdict(list)
    for row in rows:
        if row.ts_utc is not None or row.time_hours is None:
            continue
        by_time[row.time_hours].append(row)
    return [group for group in by_time.values() if len(group) > 1]


def duplicate_relative_time_flag(*, time_hours: float, row_count: int) -> ValidationFlag:
    """Build the warn-severity flag carried by every row of a duplicate group."""
    return build_validation_flag(
        rule=DUPLICATE_TIMESTAMP_CODE,
        severity="warn",
        message="Another row reports this metric at the same relative time",
        params={"time_hours": time_hours, "row_count": row_count},
    )
