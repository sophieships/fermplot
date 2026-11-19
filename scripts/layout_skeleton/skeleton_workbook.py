"""Write the skeleton of one worksheet of an xlsx workbook: its layout and cell kinds, no value.

fermPlot's own workbook reader reads the sheet, so the skeleton holds the cells the app
reads. Each cell keeps its kind: text, number, boolean, date and time, time of day,
duration, error, or formula with no cached value. Header, group label and units cells
keep their text. Merges, hidden rows and columns, the date system and the sheet's
extent are carried over. The written workbook is read back and refused unless it keeps
the layout and holds no input value.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from datetime import date, time, timedelta
from decimal import localcontext

from app.core.layout_profile.workbook_cells import raw_text
from app.core.layout_profile.xlsx_sheet import column_letters, reference
from skeleton_layout import Layout
from skeleton_reading import SPACE, SkeletonRefused
from skeleton_rewrite import Report, input_values, plan
from skeleton_sheet import Sheet, as_moment, only_worksheet, read_sheet
from skeleton_times import DURATION_RE
from skeleton_values import has_word_character, parse_number
from skeleton_xlsx import Writer, hidden_spans, kept_merges, package, worksheet_part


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
    exclude: WrittenValues,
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
    same = (copy.layout, copy.hidden, copy.date1904, len(copy.rows), copy.width)
    if same != (source.layout, source.hidden, source.date1904, len(kept), source.width):
        raise SkeletonRefused("the skeleton reads as another table; nothing could be kept safely")
    if sorted(copy.merges) != sorted(kept_merges(source, moved)):
        raise SkeletonRefused("the skeleton lost a merged range")
    hidden = {moved[row] for row in source.facts.hidden_rows if row in moved}
    if copy.facts.hidden_rows != hidden or hidden_spans(copy.facts) != hidden_spans(source.facts):
        raise SkeletonRefused("the skeleton lost a hidden row or column")
    unchanged, masked = header_rows(source.layout, mask_headers)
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
                copied = new == old and isinstance(new, str) and has_word_character(new)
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


def skeletonize_workbook(
    data: bytes,
    *,
    sheet: str | None = None,
    rows: int | None = None,
    mask_headers: bool = False,
    seed: int | None = None,
) -> WorkbookSkeleton:
    """Return the skeleton of one worksheet as a workbook of that sheet alone.

    `sheet` names the worksheet, by default the workbook's only one. `rows` keeps that
    many rows of the table below its header; rows above the table and blank rows are
    always kept.

    Raises:
        SkeletonRefused: When the sheet cannot be read, holds a cell that cannot be
            replaced in kind, or a value could survive.
    """
    name = sheet if sheet is not None else only_worksheet(data)
    source = read_sheet(data, name)
    kept = source.chosen_rows(rows)
    table = source.tokens()
    longest = max((len(token) for cells in table for token in cells), default=0)
    with localcontext() as context:
        context.prec = max(context.prec, 2 * longest + 10)
        rng = random.Random(seed)
        exclude = WrittenValues(input_values(table, source.layout))
        chosen = [table[row] for row in kept]
        planned, report = plan(chosen, source.layout, mask_headers, rng, exclude)
        written = write(source, kept, planned, rng, report, mask_headers)
    check(source, kept, written, exclude, report, mask_headers)
    return WorkbookSkeleton(written, name, report)
