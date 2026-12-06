"""Write the skeleton of one worksheet, keeping its layout, cell kinds and status words.

fermPlot's own workbook reader reads the sheet, so the skeleton holds the cells the app
reads. Each cell keeps its kind: text, number, boolean, date and time, time of day,
duration, error, or formula with no cached value. Header, group label and units cells
keep their text. Merges, hidden rows and columns, the date system and the sheet's
extent are carried over. The written workbook is read back to check its layout and
verify that only reported input text survives.
"""

from __future__ import annotations

import math
import random
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, time, timedelta
from decimal import localcontext
from itertools import pairwise
from pathlib import Path

from app.core.layout_profile.container import MAX_BYTES
from app.core.layout_profile.workbook_cells import raw_text
from app.core.layout_profile.xlsx_sheet import column_letters, reference
from skeleton_layout import Layout
from skeleton_reading import SPACE, SkeletonRefused
from skeleton_rewrite import Report, header_texts, input_values, plan
from skeleton_sheet import Sheet, as_moment, as_span, only_worksheet, parse_span, read_sheet
from skeleton_times import DURATION_RE
from skeleton_values import ATTEMPTS, has_word_character, parse_number
from skeleton_xlsx import DAY, Writer, hidden_spans, kept_merges, package, worksheet_part

CLOCK_ROOM = timedelta(hours=4)


@dataclass
class WorkbookSkeleton:
    """The written one-sheet workbook, the sheet it holds and the text it kept."""

    data: bytes
    sheet: str
    report: Report


def written_variants(text: str) -> list[str]:
    """Return the other texts a number or a time of day is read back as.

    A number reads back as its shortest decimal, so `3.20` reads as `3.2`. A time of
    day past 24 hours wraps into its day.
    """
    variants = []
    parsed = parse_number(text)
    if parsed is not None and parsed[0].separator != ",":
        number = float(text)
        if math.isfinite(number):
            variants.append(raw_text(number))
    match = DURATION_RE.fullmatch(text)
    if match and int(match.group("H")) >= 24:
        variants.append(f"{int(match.group('H')) % 24:02d}{text[match.end('H') :]}")
    return variants


class WrittenValues(set):
    """Input values as text, which also hold a replacement that reads back as one."""

    def __contains__(self, text: object) -> bool:
        """Tell whether `text`, or the value it reads back as, is an input value."""
        if super().__contains__(text):
            return True
        found = written_variants(text) if isinstance(text, str) else []
        return any(super(WrittenValues, self).__contains__(variant) for variant in found)


def read_workbook(path: Path) -> bytes:
    """Return a workbook's bytes, refusing one over the reader's bound before reading it."""
    size = path.stat().st_size
    if size > MAX_BYTES:
        raise SkeletonRefused(f"the workbook is {size} bytes; at most {MAX_BYTES} are read")
    return path.read_bytes()


def clock_cells(source: Sheet, kept: list[int]) -> list[tuple[int, int, bool]]:
    """Return each time cell of the columns holding a time of day, in order.

    Each is its kept row and column, and whether it is a time of day, not a duration.
    Refuses a column whose times of day span so much of the day that every shift that
    keeps their order keeps them close to their own times.

    Raises:
        SkeletonRefused: When a column's times of day leave less than `CLOCK_ROOM` of the day.
    """
    table = [(new_row, row) for new_row, row in enumerate(kept) if row >= source.layout.data_start]
    cells = []
    for column in range(source.width):
        values = [(new_row, source.rows[row][column]) for new_row, row in table]
        clocks = [as_span(value) for _, value in values if isinstance(value, time)]
        if not clocks:
            continue
        if max(clocks) - min(clocks) > DAY - CLOCK_ROOM:
            where = reference(source.name, source.layout.data_start, column)
            raise SkeletonRefused(f"{where}: its times of day span the day; no shift hides them")
        cells += [
            (new_row, column, isinstance(value, time))
            for new_row, value in values
            if isinstance(value, (time, timedelta))
        ]
    return cells


def clock_steps(spans: Iterable[tuple[int, timedelta]]) -> dict[int, list[bool]]:
    """Return, per column, whether each time falls at or after the one above it.

    A shift that carries some times of a column past midnight and not others reverses a
    step, which a layout reads as the clock restarting.
    """
    columns: dict[int, list[timedelta]] = {}
    for column, span in spans:
        columns.setdefault(column, []).append(span)
    return {column: [a <= b for a, b in pairwise(found)] for column, found in columns.items()}


def header_rows(layout: Layout, mask_headers: bool) -> tuple[set[int], set[int]]:
    """Return the rows kept as written, and the header rows masked."""
    header = {row for row in (layout.groups, layout.header) if row is not None}
    units = {layout.units} if layout.units is not None else set()
    return (units, header) if mask_headers else (units | header, set())


def write(
    source: Sheet,
    kept: list[int],
    planned: list[list[str]],
    rng: random.Random,
    report: Report,
    mask_headers: bool,
) -> bytes:
    """Return the workbook of the kept rows, each cell written from its planned text."""
    writer = Writer(source, rng, report)
    unchanged = header_rows(source.layout, mask_headers)[0]
    rows: dict[int, list[str]] = {}
    for new_row, row in enumerate(kept):
        for column in range(source.width):
            at = f"{column_letters(column)}{new_row + 1}"
            cell = writer.cell(row, column, planned[new_row][column], row in unchanged, at)
            if cell is not None:
                rows.setdefault(new_row, []).append(cell)
    if source.facts.extent is not None and kept:
        last_row, last_column = len(kept) - 1, source.width - 1
        if source.kind(kept[-1], last_column) == "empty":
            marker = f'<c r="{column_letters(last_column)}{last_row + 1}" s="0"/>'
            rows.setdefault(last_row, []).append(marker)
    moved = {row: new_row for new_row, row in enumerate(kept)}
    hidden = {moved[row] for row in source.facts.hidden_rows if row in moved}
    worksheet = worksheet_part(rows, hidden, source, kept_merges(source, moved))
    return package(source, worksheet, writer)


def check(
    source: Sheet,
    kept: list[int],
    data: bytes,
    exclude: set[str],
    report: Report,
    mask_headers: bool,
) -> None:
    """Read the written workbook back and refuse it unless it keeps the layout and no value.

    Every kept cell keeps its kind and number format; header, group and units rows keep
    their cells. No other cell holds an input value outside the kept text, and no text
    cell holds a non-ASCII character outside it: every replacement is ASCII.

    Raises:
        SkeletonRefused: When the skeleton changed the layout or holds an input value.
    """
    copy = read_sheet(data, source.name)
    moved = {row: new_row for new_row, row in enumerate(kept)}
    same = (copy.layout, copy.date1904, len(copy.rows), copy.width)
    if same != (source.layout, source.date1904, len(kept), source.width):
        raise SkeletonRefused("the skeleton reads as another table; nothing could be kept safely")
    if sorted(copy.merges) != sorted(kept_merges(source, moved)):
        raise SkeletonRefused("the skeleton lost a merged range")
    hidden = {moved[row] for row in source.facts.hidden_rows if row in moved}
    if copy.facts.hidden_rows != hidden or hidden_spans(copy.facts) != hidden_spans(source.facts):
        raise SkeletonRefused("the skeleton lost a hidden row or column")
    cells = clock_cells(source, kept)
    before = clock_steps((c, as_span(source.rows[kept[r]][c])) for r, c, _ in cells)
    if clock_steps((c, as_span(copy.rows[r][c])) for r, c, _ in cells) != before:
        raise SkeletonRefused("the skeleton moved a time of day past midnight")
    unchanged, masked = header_rows(source.layout, mask_headers)
    headers = header_texts(source.tokens(), source.layout)
    structure = unchanged | masked
    others = [r for r in range(len(source.rows)) if r not in structure]
    values = [source.rows[r][c] for r in others for c in range(source.width)]
    moments = {as_moment(value) for value in values if isinstance(value, date)}
    spans = {value for value in values if isinstance(value, (time, timedelta))}
    pieces = sorted({text for _, text in report.kept}, key=len, reverse=True)
    for new_row, row in enumerate(kept):
        for column in range(source.width):
            where = reference(source.name, row, column)
            old, new = source.rows[row][column], copy.rows[new_row][column]
            if copy.kind(new_row, column) != source.kind(row, column):
                raise SkeletonRefused(f"{where}: the skeleton changed the cell's kind")
            if copy.facts.shown.get((new_row, column)) != source.facts.shown.get((row, column)):
                raise SkeletonRefused(f"{where}: the skeleton changed the cell's number format")
            if row in unchanged:
                copied = new != old
            elif row in masked:
                held = isinstance(new, str) and (new == old or new.strip(SPACE) in headers)
                copied = held and has_word_character(new)
            elif isinstance(new, str):
                core = new.strip(SPACE)
                rest = core
                for piece in pieces:
                    rest = rest.replace(piece, "")
                copied = (core in exclude and has_word_character(rest)) or not rest.isascii()
            elif isinstance(new, bool):
                copied = False
            elif isinstance(new, float):
                copied = raw_text(new) in exclude
            elif isinstance(new, date):
                copied = as_moment(new) in moments
            else:
                copied = new in spans
            if copied:
                raise SkeletonRefused(f"{where}: a value could survive; could not be skeletonized")


class WorkbookExport:
    """A worksheet and the rows and clock ordering its skeleton must keep."""

    def __init__(self, data: bytes, sheet: str | None, rows: int | None) -> None:
        """Read the selected worksheet and prepare it for shared replacements."""
        from skeleton_rewrite import Table

        name = sheet if sheet is not None else only_worksheet(data)
        self.source = source = read_sheet(data, name)
        self.kept = source.chosen_rows(rows)
        cells = source.tokens()
        self.clocks = clock_cells(source, self.kept)
        self.clock_rejections = 0
        self.steps = clock_steps(
            (column, as_span(source.rows[self.kept[row]][column])) for row, column, _ in self.clocks
        )
        header = source.layout.header
        self.table = Table(
            cells,
            source.layout,
            [] if header is None else source.rows[header],
            WrittenValues(input_values(cells, source.layout)),
            kept_rows=self.kept,
            cell_kind=source.kind,
            accepts_shift=self.accepts_shift if self.clocks else None,
        )

    def accepts_shift(self, shifted: dict[str, str]) -> bool:
        """Tell whether the shift keeps the order of times in each clock column."""
        spans = (
            (column, parse_span(shifted[self.table.cells[self.kept[row]][column]]), clock)
            for row, column, clock in self.clocks
        )
        if (
            clock_steps((c, span % DAY if clock else span) for c, span, clock in spans)
            == self.steps
        ):
            return True
        self.clock_rejections += 1
        if self.clock_rejections == ATTEMPTS:
            raise SkeletonRefused("no shift keeps every time of day on its side of midnight")
        return False

    def render(
        self,
        planned: list[list[str]],
        report: Report,
        rng: random.Random,
        exclude: set[str],
        mask_headers: bool,
    ) -> WorkbookSkeleton:
        """Write the planned worksheet and verify that it reads as expected."""
        with localcontext() as context:
            longest = max((len(token) for row in planned for token in row), default=0)
            context.prec = max(context.prec, 2 * longest + 10)
            data = write(self.source, self.kept, planned, rng, report, mask_headers)
        check(self.source, self.kept, data, exclude, report, mask_headers)
        return WorkbookSkeleton(data, self.source.name, report)


def skeletonize_workbook(
    data: bytes,
    *,
    sheet: str | None = None,
    rows: int | None = None,
    mask_headers: bool = False,
    seed: int | None = None,
    keep_tokens: Sequence[str] = (),
) -> WorkbookSkeleton:
    """Return the skeleton of one worksheet as a workbook of that sheet alone.

    `sheet` names the worksheet, by default the workbook's only one. `rows` keeps that
    many rows of the table below its header; rows above the table and blank rows are
    always kept.

    Raises:
        SkeletonRefused: When the sheet cannot be read, holds a cell that cannot be
            replaced in kind, or a value could survive.
    """
    from skeleton_set import SetPlan

    source = WorkbookExport(data, sheet, rows)
    shared = SetPlan([source.table], random.Random(seed), mask_headers, keep_tokens)
    planned, report = plan(source.table, shared)
    return source.render(planned, report, shared.rng, shared.exclude, shared.mask_headers)
