"""A typed worksheet, its table layout, and the text each cell is planned from."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from skeleton_layout import Layout, find_workbook_layout
from skeleton_reading import SPACE, SkeletonRefused
from skeleton_times import DURATION_RE
from skeleton_xlsx_read import Merge, SheetFacts, read_worksheet, reference
from skeleton_xlsx_values import Value, raw_text

MICROSECOND = timedelta(microseconds=1)


def fraction_digits(microseconds: Iterable[int]) -> int:
    """Return how many fractional-second digits write every one of these times exactly."""
    found = list(microseconds)
    if not any(found):
        return 0
    return 3 if all(micro % 1000 == 0 for micro in found) else 6


def as_span(value: Value) -> timedelta:
    """Return a time of day as the span since midnight, a duration as itself."""
    if isinstance(value, timedelta):
        return value
    if not isinstance(value, time):
        raise SkeletonRefused(f"expected a clock or duration cell, found {type(value).__name__}")
    return timedelta(
        hours=value.hour, minutes=value.minute, seconds=value.second, microseconds=value.microsecond
    )


def as_moment(value: date) -> datetime:
    """Return a date as its midnight, a date and time as itself."""
    if isinstance(value, datetime):
        return value
    return datetime.combine(value, time())


@dataclass
class Sheet:
    """One worksheet as fermPlot reads it, every row from column A at one width.

    Attributes:
        name: The sheet's name.
        hidden: Whether the workbook hides it.
        date1904: Whether the workbook counts dates from 1904.
        rows: Every row up to the sheet's extent, each as wide as the sheet.
        merges: The merged ranges, zero-based and inclusive.
        facts: The sheet's errors, uncached formulas, number formats, visibility and extent.
        layout: The names, units, groups, and data start of the table.
    """

    name: str
    hidden: bool
    date1904: bool
    rows: list[list[Value]]
    merges: list[Merge]
    facts: SheetFacts
    layout: Layout

    @property
    def width(self) -> int:
        """Return the number of columns from column A to the sheet's last."""
        return len(self.rows[0]) if self.rows else 0

    def kind(self, row: int, column: int) -> str:
        """Return a cell's kind: a date and a date with a time are both `moment`."""
        if (row, column) in self.facts.errors:
            return "error"
        if (row, column) in self.facts.uncached:
            return "uncached"
        value = self.rows[row][column]
        if isinstance(value, str):
            return "text" if value else "empty"
        if isinstance(value, bool):
            return "boolean"
        if isinstance(value, float):
            return "number"
        if isinstance(value, date):
            return "moment"
        return "time" if isinstance(value, time) else "duration"

    def blank(self, row: int) -> bool:
        """Tell whether a row holds no cell beyond blank text."""
        return all(
            self.kind(row, column) in ("empty", "text") and not str(value).strip(SPACE)
            for column, value in enumerate(self.rows[row])
        )

    def chosen_rows(self, limit: int | None) -> list[int]:
        """Return the rows to keep: all above the table, every blank one, `limit` of the rest."""
        kept, read = [], 0
        for row in range(len(self.rows)):
            if row < self.layout.data_start or self.blank(row):
                kept.append(row)
            elif limit is None or read < limit:
                kept.append(row)
                read += 1
        return kept

    def tokens(self) -> list[list[str]]:
        """Return every cell as the text a replacement is planned from.

        A number is its shortest decimal; a date is ISO 8601, with a clock when the sheet
        holds any; a time of day or a duration is `h:mm:ss`. Every date and time of one
        family is written to one precision, so one shift moves each whole. A boolean,
        an error and an uncached formula are not planned.

        Raises:
            SkeletonRefused: When a duration is negative.
        """
        cells = [value for row in self.rows for value in row]
        moments = [value for value in cells if isinstance(value, date)]
        clock = any(isinstance(value, datetime) for value in moments)
        moment_digits = fraction_digits(as_moment(value).microsecond for value in moments)
        spans = [value for value in cells if isinstance(value, (time, timedelta))]
        span_digits = fraction_digits(as_span(value).microseconds for value in spans)
        table = []
        for row, values in enumerate(self.rows):
            out = []
            for column, value in enumerate(values):
                if (row, column) in self.facts.errors or (row, column) in self.facts.uncached:
                    out.append("")
                elif isinstance(value, str):
                    out.append(value.strip(SPACE))
                elif isinstance(value, bool):
                    out.append("")
                elif isinstance(value, float):
                    out.append(raw_text(value))
                elif isinstance(value, date):
                    out.append(moment_text(as_moment(value), clock, moment_digits))
                else:
                    span = as_span(value)
                    if span < timedelta(0):
                        where = reference(self.name, row, column)
                        raise SkeletonRefused(f"{where}: a negative duration cannot be shifted")
                    out.append(span_text(span, span_digits, padded=isinstance(value, time)))
            table.append(out)
        return table


def moment_text(moment: datetime, clock: bool, digits: int) -> str:
    """Write a date and time as ISO 8601: the date alone when the sheet holds no clock."""
    text = f"{moment.year:04d}-{moment.month:02d}-{moment.day:02d}"
    if not clock:
        return text
    text += f"T{moment.hour:02d}:{moment.minute:02d}:{moment.second:02d}"
    return text + (f".{moment.microsecond:06d}"[: digits + 1] if digits else "")


def span_text(span: timedelta, digits: int, padded: bool) -> str:
    """Write a span as `h:mm:ss`, with two hour digits when padded."""
    seconds, micro = divmod(span // MICROSECOND, 1_000_000)
    hours, rest = divmod(seconds, 3600)
    text = (f"{hours:02d}" if padded else str(hours)) + f":{rest // 60:02d}:{rest % 60:02d}"
    return text + (f".{micro:06d}"[: digits + 1] if digits else "")


def parse_span(text: str) -> timedelta:
    """Return the span an `h:mm:ss[.f]` text writes."""
    match = DURATION_RE.fullmatch(text)
    if match is None:
        raise ValueError(text)
    micro = int((match.group("f") or "").ljust(6, "0")[:6])
    hours, minutes, seconds = (int(match.group(name)) for name in ("H", "M", "S"))
    return timedelta(hours=hours, minutes=minutes, seconds=seconds, microseconds=micro)


def read_sheet(data: bytes, name: str) -> Sheet:
    """Read one worksheet and find its table from its typed cells.

    Raises:
        SkeletonRefused: When the reader refuses the workbook or the sheet.
    """
    sheet = read_worksheet(data, name)
    bottom, right = sheet.facts.extent or (-1, -1)
    groups = {
        row
        for (row, column), end in sheet.merges
        if (row, column) != end
        and row <= bottom
        and column <= right
        and str(sheet.rows[row][column]).strip()
    }
    layout = find_workbook_layout(sheet.rows, groups)
    return Sheet(name, sheet.hidden, sheet.date1904, sheet.rows, sheet.merges, sheet.facts, layout)
