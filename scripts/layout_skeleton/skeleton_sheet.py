"""One worksheet as fermPlot's workbook reader reads it, and the text each cell is planned from."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from app.core.layout_profile.refusal import LayoutRefusal
from app.core.layout_profile.workbook_cells import raw_text
from app.core.layout_profile.workbook_survey import SheetCells, SheetSurvey
from app.core.layout_profile.xlsx_grid import Grid, Merge, Value, read_grid
from app.core.layout_profile.xlsx_parts import Book
from app.core.layout_profile.xlsx_sheet import SheetFacts, reference
from skeleton_layout import Layout
from skeleton_reading import SPACE, SkeletonRefused
from skeleton_times import DURATION_RE

MICROSECOND = timedelta(microseconds=1)


def fraction_digits(microseconds: Iterable[int]) -> int:
    """Return how many fractional-second digits write every one of these times exactly."""
    found = list(microseconds)
    if not any(found):
        return 0
    return 3 if all(micro % 1000 == 0 for micro in found) else 6


def as_span(value: time | timedelta) -> timedelta:
    """Return a time of day as the span since midnight, a duration as itself."""
    if isinstance(value, timedelta):
        return value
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
        facts: What calamine does not say: errors, uncached formulas, number formats,
            hidden rows and columns, the extent.
        layout: The table the app's survey finds on the sheet.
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
    """Read one worksheet with fermPlot's workbook reader and find its table.

    Raises:
        SkeletonRefused: When the reader refuses the workbook or the sheet.
    """
    try:
        parts, grid = read_grid(data, name)
    except LayoutRefusal as error:
        raise SkeletonRefused(str(error)) from error
    facts = parts.facts
    last_row, last_column = facts.extent or (-1, -1)
    width = max(grid.offset + max(map(len, grid.rows), default=0), last_column + 1)
    rows: list[list[Value]] = []
    for index in range(max(len(grid.rows), last_row + 1)):
        cells = grid.rows[index] if index < len(grid.rows) else []
        row: list[Value] = [""] * width
        row[grid.offset : grid.offset + len(cells)] = cells
        rows.append(row)
    layout = find_table(name, parts.sheet_hidden, grid)
    return Sheet(name, parts.sheet_hidden, parts.date1904, rows, grid.merges, facts, layout)


def find_table(name: str, hidden: bool, grid: Grid) -> Layout:
    """Return the layout of the table fermPlot's survey drafts from on this sheet."""
    cells = SheetCells(grid)
    candidates = cells.candidates()
    survey = SheetSurvey(name, "worksheet", hidden, cells.height, cells.width, None, candidates)
    table = survey.primary
    if table is None:
        return Layout(header=None, units=None, data_start=0)
    names = table.header_row + table.header_rows - 1
    return Layout(
        header=names,
        units=names + 1 if table.units else None,
        data_start=table.data_start,
        groups=table.header_row if table.header_rows == 2 else None,
    )


def only_worksheet(data: bytes) -> str:
    """Return the name of a workbook's one worksheet.

    Raises:
        SkeletonRefused: When the workbook cannot be read or holds several worksheets.
    """
    try:
        names = [entry.name for entry in Book(data).sheets if entry.kind == "worksheet"]
    except LayoutRefusal as error:
        raise SkeletonRefused(str(error)) from error
    if len(names) == 1:
        return names[0]
    listed = ", ".join(repr(name) for name in names) or "none"
    raise SkeletonRefused(f"pass --sheet NAME to choose a worksheet: {listed}")
