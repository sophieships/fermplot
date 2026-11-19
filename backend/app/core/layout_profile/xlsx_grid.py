"""Reading a workbook's worksheets into cell grids with calamine, bounded and checked."""

from __future__ import annotations

import io
from dataclasses import dataclass

from python_calamine import CalamineError, CalamineWorkbook

from app.core.layout_profile.container import MAX_BYTES, NUL
from app.core.layout_profile.grammar import MAX_SHEET_NAME_CHARS
from app.core.layout_profile.refusal import LayoutRefusal, bound_refusal, echo
from app.core.layout_profile.workbook_cells import TypedValue
from app.core.layout_profile.xlsx_bounds import check, check_area, invalid
from app.core.layout_profile.xlsx_parts import Book, Parts
from app.core.layout_profile.xlsx_sheet import reference

Value = str | TypedValue
Merge = tuple[tuple[int, int], tuple[int, int]]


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


def _nameable(sheet: str) -> None:
    if not 0 < len(sheet) <= MAX_SHEET_NAME_CHARS:
        raise invalid(
            "sheet_name",
            f"Sheet {echo(sheet)!r} has a name of {len(sheet)} characters; a layout names"
            f" a sheet of 1 to {MAX_SHEET_NAME_CHARS}, as Excel does",
            sheet=echo(sheet),
        )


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
                    _nameable(entry.name)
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
