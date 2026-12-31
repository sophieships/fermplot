"""Reading one sheet of an xlsx workbook as a table: its header found, its cells checked."""

from __future__ import annotations

from collections.abc import Iterator, Sequence

from app.core.layout_profile.cells import is_missing, trailing_unit
from app.core.layout_profile.columns import Column, Selection, TimeColumn, Timestamp, reads_numbers
from app.core.layout_profile.grammar import LayoutProfile, TableLayout, WorkbookContainer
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
    cell_refusal,
    echo,
    repeated_header,
)
from app.core.layout_profile.sections import SectionRead, read_sections
from app.core.layout_profile.units import changed_time_header
from app.core.layout_profile.workbook_cells import Cell, Typed, raw_text, shown, typed
from app.core.layout_profile.workbook_headers import combine, fallbacks, span
from app.core.layout_profile.xlsx_bounds import check, check_area
from app.core.layout_profile.xlsx_grid import Merge, Value, read_grid
from app.core.layout_profile.xlsx_parts import Parts, percent_format
from app.core.layout_profile.xlsx_sheet import column_letters, reference

REPORTED_HEADER_LIMIT = 20


def _field(column: Column) -> str:
    if isinstance(column, TimeColumn):
        return "timestamp" if isinstance(column.time, Timestamp) else "time_hours"
    return column.role


class SheetTable:
    """One sheet's rows from its header down, with the sheet cell behind every position.

    Attributes:
        header_index: The zero-based sheet row of the header, or of its group labels.
        header_rows: How many rows the header takes.
        units: The units row's text, when the profile declares one and the sheet has it.
        total_rows: The sheet's rows from row 1 to its last row with content.
        series_rows: Nothing: a sheet holds no blocks, so no read block names a series.
    """

    series_rows: tuple[tuple[str, int, int], ...] = ()

    def __init__(
        self,
        profile: TableLayout,
        container: WorkbookContainer,
        parts: Parts,
        grid: list[list[Value]],
        offset: int,
        merges: list[Merge],
    ) -> None:
        self.series = isinstance(profile, LayoutProfile) and profile.target == "timeseries"
        self.sheet = container.sheet
        self.parts = parts
        self.facts = parts.facts
        self.grid = grid
        self.offset = offset
        last_row, right = parts.facts.extent or (-1, -1)
        self.width = max(offset + max((len(row) for row in grid), default=0), right + 1)
        self.total_rows = max(len(grid), last_row + 1)
        self.find = profile.header.find
        self.missing = frozenset(marker.casefold() for marker in profile.number.missing)
        check_area(self.sheet, self.total_rows, max(self.width, len(self.find)))
        self.header_rows = 0 if profile.header.unnamed else container.header_rows
        self.merges = sorted(merges)
        self.group_spans: dict[int, list[tuple[int, int]]] = {}
        filled = 0
        for (top, first), (_, last) in self.merges:
            self.group_spans.setdefault(top, []).append((first, last))
            filled += max(min(last + 1, self.width) - first - 1, 0)
        if self.header_rows > 1:
            check("merged_cells", filled, sheet=self.sheet)
        self.fallbacks = fallbacks(self.find)
        self.columns = profile.columns
        self.unread = profile.unread_rows
        self.decimal = profile.number.decimal
        self.flagged_cells: dict[int, set[int]] = {}
        for row, column in [*self.facts.errors, *self.facts.uncached]:
            self.flagged_cells.setdefault(row, set()).add(column)
        self.unit_rows = int(profile.units == "row_below_header")
        self.sections: SectionRead | None = None
        self.header_index, self.left, self.groups = (
            (0, 0, None) if profile.header.unnamed else self._find_header(profile)
        )
        if (end := profile.header.end_row) is not None:
            self.sections = SectionRead(
                self.header_index, min(self.total_rows, end), (), frozenset()
            )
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
        self.last_timestamp: dict[int, int] = {}
        self.excel_time_rows: tuple[int, int] | None = None

    def timestamp_context(
        self, row: int, position: int, first: int | None = None
    ) -> dict[str, bool]:
        """Track the first close pair and identify rounding in a channel's duplicate refusal.

        A duplicate can span other channels' readings, so compare its actual rows even
        after finding the pair for the file note.
        """
        column = self.left + position
        if first is not None and first != row:
            if self.facts.submillisecond(
                column, first, row, date1904=self.parts.date1904, duplicate=True
            ):
                return {"excel_rounding": True}
            return {}
        previous = self.last_timestamp.get(column)
        if self.excel_time_rows is None and previous != row:
            if previous is not None and self.facts.submillisecond(
                column, previous, row, date1904=self.parts.date1904
            ):
                self.excel_time_rows = (previous + 1, row + 1)
            self.last_timestamp[column] = row
        return {}

    def _value(self, row: int, column: int) -> Value:
        cells = self.grid[row] if row < len(self.grid) else []
        index = column - self.offset
        return cells[index] if 0 <= index < len(cells) else ""

    def _text(self, row: int, column: int) -> str:
        value = self._value(row, column)
        return value if isinstance(value, str) else raw_text(value)

    def _present(self, row: int, column: int) -> bool:
        return bool(self._text(row, column).strip()) or column in self.flagged_cells.get(row, ())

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

    def _find_header(self, profile: TableLayout) -> tuple[int, int, list[str] | None]:
        near: tuple[int, int] | None = None
        found: tuple[int, int, list[str] | None] | None = None
        matched: list[int] = []
        conflict = None
        width = len(self.find)
        for row in range(self.total_rows - self.header_rows + 1):
            cells, groups = self._header_cells(row)
            left = span(cells + [""] * width, self.find, self.fallbacks)
            if left is None:
                if found is None and conflict is None:
                    start = next((i for i, name in enumerate(cells) if name), len(cells))
                    if not any(cells[start + width :]):
                        conflict = changed_time_header(
                            profile,
                            self.find,
                            cells[start : start + width],
                            row + self.header_rows - 1,
                            sheet=self.sheet,
                            left=start,
                        )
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
                matched.append(row)
                found = found or (row, left, groups)
            else:
                near = near or stray
        if profile.header.repeat or (profile.blocks and profile.blocks.source == "headers"):
            left = found[1] if found else 0
            if any(self._texts(row)[left : left + width] != list(self.find) for row in matched):
                raise repeated_header(matched, self.sheet)
            self.sections = read_sections(
                profile, matched, self.total_rows, lambda row: self._texts(row)[left:]
            )
            self.series_rows = self.sections.series
            return self.sections.start, left, None
        if matched:
            data_start = matched[0] + self.header_rows + self.unit_rows
            repeats = [row for row in matched[1:] if row >= data_start]
            if repeats:
                raise repeated_header([matched[0], *repeats], self.sheet)
        if found is not None:
            return found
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
        if conflict is not None:
            raise conflict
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
            row = span(texts, self.find, self.fallbacks)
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
                self.facts.uncached[cell],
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

    def _cell(self, row: int, position: int, unselected: frozenset[int]) -> Cell:
        if position in unselected:
            return self._text(row, self.left + position)
        column = self.columns[position]
        if self.series and column.role in {"time", "value"} and self.flagged(row, position):
            key = (row, self.left + position)
            return self.facts.errors.get(key) or self.facts.uncached[key]
        text = self._checked(row, position, _field(column))
        value = self._value(row, self.left + position)
        if isinstance(value, str) or not reads_numbers(column):
            return text
        shown = self.facts.shown.get((row, self.left + position))
        if shown is not None:
            code, why = shown
            if column.role in {"value", "analyte"} and percent_format(code):
                return Typed(value, text, percent_format=code)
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

    def rows(self, width: int, unselected: Selection) -> Iterator[tuple[int, list[Cell] | None]]:
        """Yield each data row's sheet index with its cells, or None for a blank row.

        Cells outside the selection are unchecked. Errors in a time-series value
        or clock retain their text and are flagged for the omission report.
        """
        end = self.total_rows if self.sections is None else self.sections.end
        for row in range(self.data_start, end):
            if self.sections and row in self.sections.repeated:
                continue
            self._refuse_stray(row)
            if self.unread is not None and self.unread.holds(
                self._text(row, self.left + self.unread.column)
            ):
                cells: list[Cell] = [
                    self._text(row, self.left + position) for position in range(width)
                ]
            else:
                unread = unselected.unread
                if unselected.key is not None:
                    key = self._checked(row, unselected.key, "series_key")
                    missing = is_missing(key, self.missing)
                    unread = unselected.elsewhere if missing else unselected.outside(key.strip())
                cells = [self._cell(row, position, unread) for position in range(width)]
            blank = row not in self.flagged_cells and all(
                isinstance(cell, str) and not cell.strip() for cell in cells
            )
            yield row, None if blank else cells

    def flagged(self, index: int, position: int) -> bool:
        """Return whether one data cell holds an error value or a formula with no cached value."""
        return self.left + position in self.flagged_cells.get(index, ())

    def preamble(self, limit: int) -> Iterator[tuple[int, int, str]]:
        for row in range(min(self.header_index, limit)):
            for column in range(self.width):
                yield row, column, self._text(row, column)

    def sample_row(self, index: int, cells: Sequence[Cell]) -> list[str]:
        """Return a data row's cells as an inspection's sample shows them."""
        return [shown(self._value(index, self.left + p), self.decimal) for p in range(len(cells))]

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
            **(self.sections.accounting(self.total_rows, self.find) if self.sections else {}),
            **({"excel_time_rows": self.excel_time_rows} if self.excel_time_rows else {}),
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


def read_sheet(data: bytes, profile: TableLayout, container: WorkbookContainer) -> SheetTable:
    """Read the declared sheet and find its header.

    Raises:
        LayoutRefusal: The refusals of :func:`read_grid`, or when the sheet holds the
            header the profile declares at no row, or at more than one.
    """
    parts, grid = read_grid(data, container.sheet)
    table = SheetTable(profile, container, parts, grid.rows, grid.offset, grid.merges)
    if profile.blocks and profile.blocks.source == "sheets" and profile.series is None:
        table.series_rows = tuple((b.label, 0, 0) for b in profile.blocks.read)
    return table
