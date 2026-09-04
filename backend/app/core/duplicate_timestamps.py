"""The duplicate-timestamp rule shared by parsing, validation, and the read path.

One rule spans several places, so its code string, its two rejections, and its
warning flag live together: a timestamp-shaped source that reports one metric at
one instant twice is rejected before any row is staged, whether the repeat is one
column repeating an instant or two columns spelling one metric; a ``Time (h)``
source that repeats a relative time keeps both rows and marks them. See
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


class DuplicateMetricInstantError(ValueError):
    """Raised when two source columns resolve to one metric at one source instant.

    The parse-time check keys on the source column, which is all it can key on before
    metric resolution runs. Two differently spelled headers for one probe survive it and
    would otherwise reach the curated partial unique index as an opaque integrity error.
    """

    code = DUPLICATE_TIMESTAMP_CODE

    def __init__(
        self,
        *,
        metric_code: str,
        ts_utc: datetime,
        first_column_name: str,
        first_row_index: int,
        second_column_name: str,
        second_row_index: int,
    ) -> None:
        self.metric_code = metric_code
        self.ts_utc = ts_utc
        # Sorted so the message and context do not depend on the order the raw rows
        # came back from the database.
        ordered = sorted(
            (
                (first_row_index, first_column_name),
                (second_row_index, second_column_name),
            )
        )
        self.row_indexes = [row_index for row_index, _ in ordered]
        self.column_names = [column_name for _, column_name in ordered]
        super().__init__(
            f"Columns {self.column_names[0]!r} and {self.column_names[1]!r} both report "
            f"metric {metric_code!r} at {ts_utc.isoformat()}: "
            # One-based to match how a spreadsheet counts data rows.
            f"rows {self.row_indexes[0] + 1} and {self.row_indexes[1] + 1}"
        )

    @property
    def context(self) -> dict[str, Any]:
        """Metric, instant, and both source columns for the job's error record."""
        return {
            "metric": self.metric_code,
            "ts_utc": self.ts_utc.isoformat(),
            "columns": self.column_names,
            "row_indexes": self.row_indexes,
            "rows": [row_index + 1 for row_index in self.row_indexes],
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
