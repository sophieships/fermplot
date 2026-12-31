"""Read one physical column per time point, retaining physical cell addresses."""

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from app.core.layout_profile.columns import Selection
from app.core.layout_profile.container import (
    DELIMITERS,
    NUL,
    Table,
    decode,
    loose_cells,
    split_lines,
)
from app.core.layout_profile.delimited_rows import data_rows
from app.core.layout_profile.grammar import MAX_COLUMNS, TableLayout, WorkbookContainer
from app.core.layout_profile.refusal import (
    LAYOUT_CELL_ERROR,
    LAYOUT_DISPLAY_SCALED,
    LAYOUT_FORMULA_UNCACHED,
    LAYOUT_HEADER_NOT_FOUND,
    LAYOUT_MERGED_DATA_CELL,
    LayoutRefusal,
    cell_refusal,
)
from app.core.layout_profile.sections import names_clock
from app.core.layout_profile.workbook_cells import Cell, shown, typed
from app.core.layout_profile.xlsx_grid import Grid, Value, read_grid
from app.core.layout_profile.xlsx_sheet import SheetFacts, column_letters, reference

_TIME = re.compile(
    r"^(?:time|timestamp|elapsed|zeit|hours?|age|tid|temps|laufzeit|prozesszeit)\b", re.I
)


@dataclass(frozen=True)
class Matrix:
    top: int
    left: int
    header: tuple[str, ...]
    rows: Sequence[Sequence[Value]]
    leading: Sequence[Sequence[Value]] = ()

    def columns(self) -> Iterator[tuple[int, tuple[Value, ...]]]:
        for column in range(self.left + 1, len(self.rows[0])):
            yield column, tuple(row[column] for row in self.rows)


def time_row(first: Sequence[Value]) -> int | None:
    if not first:
        return None
    left = int(not shown(first[0]) or shown(first[0]).casefold() in {"well", "well #", "well id"})
    if (
        len(first) < left + 3
        or not _TIME.match(shown(first[left]))
        or not names_clock(shown(first[left]))
    ):
        return None
    return left


def matrix(rows: Sequence[Sequence[Value]], top: int, offset: int = 0) -> Matrix | None:
    if not 2 <= len(rows) - top <= MAX_COLUMNS or top < 0:
        return None
    first = rows[top]
    left = time_row(first)
    if left is None:
        return None
    if offset or any(len(row) != len(first) for row in rows[top:]):
        return None
    header = [shown(first[left])]
    group = ""
    for row in rows[top + 1 :]:
        if time_row(row) is not None:
            return None
        name = shown(row[left])
        if left and shown(first[0]):
            group = name or group
            well = shown(row[0])
            if not well or not group:
                return None
            name = f"Well {well} / {group}"
        elif left and shown(row[0]):
            return None
        if not name:
            return None
        header.append(name)
    if len(set(header)) != len(header):
        return None
    return Matrix(top, left, tuple(header), rows[top:], rows[:top])


def grid_matrix(grid: Grid, top: int) -> Matrix | None:
    return matrix(grid.rows, top, grid.offset)


@dataclass(frozen=True, kw_only=True)
class AcrossTable(Table):
    source: Matrix
    sheet: str | None
    facts: SheetFacts

    @property
    def total_rows(self) -> int:
        return len(self.source.rows[0])

    def where(self, index: int, position: int) -> dict[str, str]:
        row = self.source.top + position
        if self.sheet is not None:
            return {"sheet": self.sheet, "cell": reference(self.sheet, row, index)}
        return {"cell": f"{column_letters(index)}{row + 1}"}

    def descriptor(self, position: int) -> dict[str, str | None]:
        return {"sheet": self.sheet, "source_row": str(self.source.top + position + 1)}

    def accounting(self) -> dict[str, object]:
        return {
            "sheet": self.sheet,
            "header_row": self.source.top + 1,
            "preamble_rows": self.source.top,
        }

    def preamble(self, limit: int) -> Iterator[tuple[int, int, str]]:
        for row, cells in enumerate(self.source.leading[:limit]):
            for column, value in enumerate(cells):
                yield row, column, shown(value)

    def rows(self, width: int, unselected: Selection) -> Iterator[tuple[int, list[Cell] | None]]:
        for column, values in self.source.columns():
            cells: list[Cell] = [v if isinstance(v, str) else typed(v) for v in values]
            yield column, cells if any(shown(v) for v in values) else None

    def check(self, grid: Grid) -> None:
        for (row, first), (_, last) in grid.merges:
            if row >= self.source.top and last > self.source.left:
                raise LayoutRefusal(
                    LAYOUT_MERGED_DATA_CELL,
                    "Unmerge measurement cells.",
                    self.where(first, row - self.source.top),
                )
        for errors, code, reason in (
            (self.facts.uncached, LAYOUT_FORMULA_UNCACHED, "has no cached result"),
            (self.facts.errors, LAYOUT_CELL_ERROR, "holds an error"),
            (self.facts.shown, LAYOUT_DISPLAY_SCALED, "has a scaled display format"),
        ):
            for row, column in errors:
                if row >= self.source.top:
                    position = row - self.source.top
                    raise cell_refusal(
                        code,
                        reason,
                        row_index=row,
                        column=self.source.header[position]
                        if position < len(self.source.header)
                        else "",
                        column_position=column,
                        field="value",
                        text="",
                        **self.where(column, position),
                    )


def read_across(data: bytes, profile: TableLayout) -> AcrossTable:
    top = profile.header.across
    assert top is not None
    container = profile.container
    sheet = None
    grid = None
    if isinstance(container, WorkbookContainer):
        sheet = container.sheet
        parts, grid = read_grid(data, sheet)
        facts = parts.facts
        source = grid_matrix(grid, top)
    else:
        delimiter = DELIMITERS[container.delimiter]
        text = decode(data, container.encoding)
        if NUL in text:
            raise LayoutRefusal(LAYOUT_HEADER_NOT_FOUND, "The table contains a NUL character.", {})
        lines = split_lines(text)
        width = len(loose_cells(lines[top], delimiter)) if top < len(lines) else 0
        rows = [cells or [] for _, cells in data_rows(lines, top, delimiter, width)]
        source = matrix(rows, 0)
        if source:
            source = Matrix(
                top,
                source.left,
                source.header,
                rows,
                [loose_cells(line, delimiter) for line in lines[:top]],
            )
        facts = SheetFacts()
    if source is None or source.header != profile.header.find:
        raise LayoutRefusal(
            LAYOUT_HEADER_NOT_FOUND, "Check the time row and channel names.", {"row": top + 1}
        )
    table = AcrossTable(
        lines=[],
        delimiter="",
        header_index=source.left,
        units=None,
        data_start=source.left + 1,
        source=source,
        sheet=sheet,
        facts=facts,
    )
    if grid is not None:
        table.check(grid)
    return table
