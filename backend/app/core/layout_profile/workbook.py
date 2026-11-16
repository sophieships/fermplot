"""Reading one sheet of an xlsx workbook as a table: its header found, its cells checked."""

from __future__ import annotations

import io
from collections.abc import Iterator
from dataclasses import dataclass

from python_calamine import CalamineError, CalamineWorkbook

from app.core.layout_profile.cells import trailing_unit
from app.core.layout_profile.container import MAX_BYTES, NUL
from app.core.layout_profile.grammar import (
    Column,
    Elapsed,
    ElapsedHms,
    LayoutProfile,
    MeasuredColumn,
    TimeColumn,
    WorkbookContainer,
)
from app.core.layout_profile.refusal import (
    LAYOUT_CELL_ERROR,
    LAYOUT_CELL_OUTSIDE_TABLE,
    LAYOUT_DISPLAY_SCALED,
    LAYOUT_FORMULA_UNCACHED,
    LAYOUT_HEADER_CELL_UNNAMED,
    LAYOUT_HEADER_NOT_FOUND,
    LAYOUT_MERGED_DATA_CELL,
    LAYOUT_SHEET_TRANSPOSED,
    LayoutRefusal,
    bound_refusal,
    cell_refusal,
    echo,
)
from app.core.layout_profile.workbook_cells import Cell, TypedValue, raw_text, typed
from app.core.layout_profile.xlsx_bounds import check, check_area, invalid
from app.core.layout_profile.xlsx_parts import Book, Parts
from app.core.layout_profile.xlsx_sheet import column_letters, reference

REPORTED_HEADER_LIMIT = 20
GROUP_SEPARATOR = " / "

Value = str | TypedValue
Merge = tuple[tuple[int, int], tuple[int, int]]


def combine(group: str, name: str) -> str:
    """Return the header text of a group label over a name: both joined, or the one present."""
    return f"{group}{GROUP_SEPARATOR}{name}" if group and name else group or name


def _field(column: Column) -> str:
    if isinstance(column, TimeColumn):
        return "time_hours" if isinstance(column.time, Elapsed | ElapsedHms) else "timestamp"
    return column.role


def _fallbacks(find: tuple[str, ...]) -> list[int]:
    table, matched = [0] * len(find), 0
    for index in range(1, len(find)):
        while matched and find[index] != find[matched]:
            matched = table[matched - 1]
        matched += find[index] == find[matched]
        table[index] = matched
    return table


def _span(cells: list[str], find: tuple[str, ...], fallbacks: list[int]) -> int | None:
    """Return where ``find`` first starts in ``cells``.

    One Knuth-Morris-Pratt pass, so a long header with a repeated prefix costs a row's
    length, not its length times the header's.
    """
    matched = 0
    for index, cell in enumerate(cells):
        while matched and cell != find[matched]:
            matched = fallbacks[matched - 1]
        matched += cell == find[matched]
        if matched == len(find):
            return index - matched + 1
    return None


class SheetTable:
    """One sheet's rows from its header down, with the sheet cell behind every position.

    Attributes:
        header_index: The zero-based sheet row of the header, or of its group labels.
        header_rows: How many rows the header takes.
        units: The units row's text, when the profile declares one and the sheet has it.
        total_rows: The sheet's rows from row 1 to its last row with content.
    """

    def __init__(
        self,
        profile: LayoutProfile,
        container: WorkbookContainer,
        parts: Parts,
        grid: list[list[Value]],
        offset: int,
        merges: list[Merge],
    ) -> None:
        self.sheet = container.sheet
        self.parts = parts
        self.facts = parts.facts
        self.grid = grid
        self.offset = offset
        last_row, right = parts.facts.extent or (-1, -1)
        self.width = max(offset + max((len(row) for row in grid), default=0), right + 1)
        self.total_rows = max(len(grid), last_row + 1)
        self.find = profile.header.find
        check_area(self.sheet, self.total_rows, max(self.width, len(self.find)))
        self.header_rows = container.header_rows
        self.merges = sorted(merges)
        self.group_spans: dict[int, list[tuple[int, int]]] = {}
        filled = 0
        for (top, first), (_, last) in self.merges:
            self.group_spans.setdefault(top, []).append((first, last))
            filled += max(min(last + 1, self.width) - first - 1, 0)
        if self.header_rows > 1:
            check("merged_cells", filled, sheet=self.sheet)
        self.fallbacks = _fallbacks(self.find)
        self.columns = profile.columns
        self.unselected = profile.outside_selection()
        self.flagged: dict[int, set[int]] = {}
        for row, column in [*self.facts.errors, *self.facts.uncached]:
            self.flagged.setdefault(row, set()).add(column)
        self.header_index, self.left, self.groups = self._find_header()
        for row in range(self.header_index, self.header_index + self.header_rows):
            for position in range(len(self.find)):
                self._checked(row, position, "header")
        start = self.header_index + self.header_rows
        self.units: list[str] | None = None
        if profile.units == "row_below_header" and start < self.total_rows:
            self._refuse_stray(start)
            self.units = [self._checked(start, p, "unit") for p in range(len(self.find))]
            start += 1
        self.data_start = start
        self._refuse_merged_data()

    def _value(self, row: int, column: int) -> Value:
        cells = self.grid[row] if row < len(self.grid) else []
        index = column - self.offset
        return cells[index] if 0 <= index < len(cells) else ""

    def _text(self, row: int, column: int) -> str:
        value = self._value(row, column)
        return value if isinstance(value, str) else raw_text(value)

    def _present(self, row: int, column: int) -> bool:
        return bool(self._text(row, column).strip()) or column in self.flagged.get(row, ())

    def _texts(self, row: int) -> list[str]:
        return [self._text(row, column).strip() for column in range(self.width)]

    def _header_cells(self, row: int) -> tuple[list[str], list[str] | None]:
        if self.header_rows == 1:
            return self._texts(row), None
        groups = self._texts(row)
        for first, last in self.group_spans.get(row, ()):
            for column in range(first + 1, min(last + 1, self.width)):
                groups[column] = groups[first]
        names = self._texts(row + 1)
        return [combine(g, n) for g, n in zip(groups, names, strict=True)], groups

    def _stray(self, row: int, left: int) -> int | None:
        right = left + len(self.find)
        return next(
            (
                column
                for column in range(self.width)
                if not left <= column < right and self._present(row, column)
            ),
            None,
        )

    def _find_header(self) -> tuple[int, int, list[str] | None]:
        near: tuple[int, int] | None = None
        width = len(self.find)
        for row in range(self.total_rows - self.header_rows + 1):
            cells, groups = self._header_cells(row)
            left = _span(cells + [""] * width, self.find, self.fallbacks)
            if left is None:
                continue
            stray = next(
                (
                    (header_row, column)
                    for header_row in range(row, row + self.header_rows)
                    if (column := self._stray(header_row, left)) is not None
                ),
                None,
            )
            if stray is None:
                return row, left, groups
            near = near or stray
        if near is not None:
            row, column = near
            cell = reference(self.sheet, row, column)
            value = echo(self._text(row, column))
            raise LayoutRefusal(
                LAYOUT_HEADER_CELL_UNNAMED,
                f"Row {row + 1} holds the profile's header, but cell {cell} ({value!r}) "
                "is not named in it",
                {"sheet": self.sheet, "cell": cell, "row": row + 1, "value": value},
            )
        self._refuse_transposed()
        raise LayoutRefusal(
            LAYOUT_HEADER_NOT_FOUND,
            f"No row of sheet {self.sheet!r} holds the profile's header",
            {
                "sheet": self.sheet,
                "header": [echo(cell) for cell in self.find[:REPORTED_HEADER_LIMIT]],
                "header_count": width,
                "rows_searched": self.total_rows,
            },
        )

    def _refuse_transposed(self) -> None:
        width = len(self.find)
        if width < 2:
            return
        for column in range(self.width):
            texts = [self._text(row, column).strip() for row in range(self.total_rows)]
            row = _span(texts, self.find, self.fallbacks)
            if row is not None:
                cell = reference(self.sheet, row, column)
                raise LayoutRefusal(
                    LAYOUT_SHEET_TRANSPOSED,
                    f"Sheet {self.sheet!r} holds the profile's header down a column from {cell}: "
                    "its table is transposed",
                    {"sheet": self.sheet, "cell": cell, "row": row + 1},
                )

    def _refuse(
        self, code: str, rule: str, row: int, position: int, text: str, field: str, **extra: object
    ) -> LayoutRefusal:
        return cell_refusal(
            code,
            rule,
            row_index=row,
            column=self.find[position],
            column_position=position,
            field=field,
            text=text,
            cell=reference(self.sheet, row, self.left + position),
            sheet=self.sheet,
            **extra,
        )

    def _checked(self, row: int, position: int, field: str) -> str:
        cell = (row, self.left + position)
        if cell in self.facts.uncached:
            raise self._refuse(
                LAYOUT_FORMULA_UNCACHED,
                "is a formula with no cached value",
                row,
                position,
                "",
                field,
            )
        error = self.facts.errors.get(cell)
        if error is not None:
            if field == "unread":
                return error
            raise self._refuse(
                LAYOUT_CELL_ERROR, "is an error value, not a reading", row, position, error, field
            )
        return self._text(row, self.left + position)

    def _refuse_stray(self, row: int) -> None:
        column = self._stray(row, self.left)
        if column is not None:
            cell = reference(self.sheet, row, column)
            value = echo(self._text(row, column) or self.facts.errors.get((row, column), ""))
            raise LayoutRefusal(
                LAYOUT_CELL_OUTSIDE_TABLE,
                f"Cell {cell} ({value!r}) holds content outside the profile's columns",
                {"sheet": self.sheet, "cell": cell, "row": row + 1, "value": value},
            )

    def _refuse_merged_data(self) -> None:
        right = self.left + len(self.find)
        for (top, first), (bottom, last) in self.merges:
            if bottom >= self.data_start and last >= self.left and first < right:
                cell = reference(self.sheet, top, first)
                span = f"{column_letters(first)}{top + 1}:{column_letters(last)}{bottom + 1}"
                raise LayoutRefusal(
                    LAYOUT_MERGED_DATA_CELL,
                    f"The merged range {span} from cell {cell} reaches the table's data rows",
                    {"sheet": self.sheet, "cell": cell, "range": span, "row": top + 1},
                )

    def _cell(self, row: int, position: int) -> Cell:
        if position in self.unselected:
            return self._text(row, self.left + position)
        column = self.columns[position]
        text = self._checked(row, position, _field(column))
        value = self._value(row, self.left + position)
        if isinstance(value, str) or not isinstance(column, MeasuredColumn):
            return text
        shown = self.facts.shown.get((row, self.left + position))
        if shown is not None:
            code, why = shown
            raise self._refuse(
                LAYOUT_DISPLAY_SCALED,
                f"is shown in the format {echo(code)!r}, {why}",
                row,
                position,
                text,
                _field(column),
                format=echo(code),
            )
        return typed(value)

    def rows(self, width: int) -> Iterator[tuple[int, list[Cell] | None]]:
        """Yield each data row's sheet index with its cells, or None for a blank row.

        Raises:
            LayoutRefusal: At the first row with content outside the profile's columns, a
                formula with no cached value, an error value in a read column, or a typed
                number Excel shows other than as the stored number.
        """
        for row in range(self.data_start, self.total_rows):
            self._refuse_stray(row)
            cells = [self._cell(row, position) for position in range(width)]
            blank = all(isinstance(cell, str) and not cell.strip() for cell in cells)
            yield row, None if blank else cells

    def where(self, index: int, position: int) -> dict[str, str]:
        """Return the sheet and cell reference a refusal at one data cell names."""
        return {"sheet": self.sheet, "cell": reference(self.sheet, index, self.left + position)}

    def descriptor(self, position: int) -> dict[str, str | None]:
        """Return the sheet and column letter a channel read from one position comes from."""
        return {"sheet": self.sheet, "column": column_letters(self.left + position)}

    def group_unit(self, position: int) -> str | None:
        """Return the unit in the group label over one position, for ``in_header``."""
        return None if self.groups is None else trailing_unit(self.groups[self.left + position])

    def header_groups(self) -> tuple[str, ...] | None:
        """Return a two-row header's group label over each position, None for one row."""
        if self.groups is None:
            return None
        return tuple(self.groups[self.left : self.left + len(self.find)])

    def accounting(self) -> dict[str, object]:
        """Return the sheet's own accounting: its name, epoch and what it hides."""
        right = self.left + len(self.find)
        return {
            "sheet": self.sheet,
            "sheet_hidden": self.parts.sheet_hidden,
            "date_epoch": 1904 if self.parts.date1904 else 1900,
            "header_rows": self.header_rows,
            "hidden_rows": sum(
                row in self.facts.hidden_rows for row in range(self.data_start, self.total_rows)
            ),
            "hidden_columns": sum(
                self.facts.column_hidden(column) for column in range(self.left, right)
            ),
        }


@dataclass(frozen=True)
class Grid:
    """One worksheet's cells as calamine reads them.

    Attributes:
        rows: Every sheet row from row 1, each from the column ``offset``.
        offset: The zero-based column of each row's first cell.
        merges: The sheet's merged ranges.
    """

    rows: list[list[Value]]
    offset: int
    merges: list[Merge]


def _book(data: bytes) -> Book:
    if len(data) > MAX_BYTES:
        raise bound_refusal("bytes", MAX_BYTES, len(data))
    return Book(data)


def _unread(sheet: str, exc: CalamineError) -> LayoutRefusal:
    return invalid("calamine", f"Sheet {sheet!r} cannot be read: {echo(str(exc))}", sheet=sheet)


def _grid(book: CalamineWorkbook, sheet: str) -> Grid:
    try:
        found = book.get_sheet_by_name(sheet)
        start, end = found.start, found.end
        if end is not None:
            check_area(sheet, end[0] + 1, end[1] + 1)
        merges = found.merged_cell_ranges or []
        rows: list[list[Value]] = list(found.iter_rows())
    except CalamineError as exc:
        raise _unread(sheet, exc) from exc
    offset = 0 if start is None else start[1]
    _refuse_nul(sheet, rows, offset)
    return Grid(rows, offset, merges)


def read_grid(data: bytes, sheet: str) -> tuple[Parts, Grid]:
    """Bound the workbook and read one worksheet's cells with calamine.

    Raises:
        LayoutRefusal: When the workbook exceeds a bound, cannot be read, has no such
            worksheet, or holds a NUL character in a text cell.
    """
    book = _book(data)
    parts = book.scan(sheet)
    try:
        calamine = CalamineWorkbook.from_filelike(io.BytesIO(book.archive()))
    except CalamineError as exc:
        raise _unread(sheet, exc) from exc
    return parts, _grid(calamine, sheet)


class Grids:
    """Every worksheet of a workbook, each scanned before one calamine workbook reads them.

    Attributes:
        sheets: Every sheet the workbook lists, in its order.
    """

    def __init__(self, data: bytes, first: str | None = None) -> None:
        """Bound the workbook and scan each worksheet's part, ``first`` before the others.

        Raises:
            LayoutRefusal: When the archive or its workbook part is past a bound or
                cannot be read.
        """
        book = _book(data)
        self.sheets = book.sheets
        self._refusals: dict[str, tuple[str, str, dict[str, object]] | None] = {}
        cells = 0
        for entry in sorted(self.sheets, key=lambda entry: entry.name != first):
            if entry.kind == "worksheet" and entry.name not in self._refusals:
                try:
                    extent = book.scan(entry.name).facts.extent
                    area = 0 if extent is None else (extent[0] + 1) * (extent[1] + 1)
                    check("survey_cells", cells + area, sheet=entry.name)
                    cells += area
                    self._refusals[entry.name] = None
                except LayoutRefusal as exc:
                    # Kept as data: a kept exception holds the inflated chunk through its traceback.
                    self._refusals[entry.name] = (exc.code, str(exc), exc.context)
        archive = book.archive()
        self._book: CalamineWorkbook | CalamineError | None = None
        if None in self._refusals.values():
            try:
                self._book = CalamineWorkbook.from_filelike(io.BytesIO(archive))
            except CalamineError as exc:
                self._book = exc

    def read(self, sheet: str) -> Grid:
        """Return one worksheet's cells.

        Raises:
            LayoutRefusal: The refusal its scan gave, or the refusals of :func:`read_grid`.
        """
        refusal = self._refusals[sheet]
        if refusal is not None:
            raise LayoutRefusal(*refusal)
        if isinstance(self._book, CalamineError):
            raise _unread(sheet, self._book) from self._book
        assert self._book is not None
        return _grid(self._book, sheet)


def read_sheet(data: bytes, profile: LayoutProfile, container: WorkbookContainer) -> SheetTable:
    """Read the declared sheet and find its header.

    Raises:
        LayoutRefusal: The refusals of :func:`read_grid`, or when the sheet holds no
            header the profile declares.
    """
    parts, grid = read_grid(data, container.sheet)
    return SheetTable(profile, container, parts, grid.rows, grid.offset, grid.merges)


def _refuse_nul(sheet: str, grid: list[list[Value]], offset: int) -> None:
    for row, cells in enumerate(grid):
        for index, value in enumerate(cells):
            if isinstance(value, str) and NUL in value:
                cell = reference(sheet, row, offset + index)
                raise invalid(
                    "nul_character",
                    f"Cell {cell} holds a NUL character, which no stored text can",
                    sheet=sheet,
                    cell=cell,
                    row=row + 1,
                )
