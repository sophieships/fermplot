"""Surveying a workbook: its sheets, the tables each holds, and the sheets that share a layout."""

from __future__ import annotations

import re
from concurrent.futures import CancelledError
from dataclasses import dataclass
from threading import Event
from typing import Literal

from app.core.layout_profile.across import grid_matrix, time_row
from app.core.layout_profile.quality_proposal import quality_signal
from app.core.layout_profile.refusal import LayoutRefusal
from app.core.layout_profile.sections import looks_valued, named_header
from app.core.layout_profile.sniff import (
    DATA_RUN,
    DATA_SHARE,
    UNIT_TOKEN_CHARS,
    unnamed_header,
)
from app.core.layout_profile.time_typing import type_time
from app.core.layout_profile.units import marks_units_row
from app.core.layout_profile.workbook_cells import shown
from app.core.layout_profile.workbook_headers import combine
from app.core.layout_profile.xlsx_grid import Grid, Grids, Value
from app.core.layout_profile.xlsx_parts import SheetKind

TIMED_ROWS = 20
FEW_ROWS = 40
HeaderRows = Literal[1, 2]
Unlikely = Literal["name", "text", "empty", "unreadable"]
_UNLIKELY_WORDS = frozenset(
    {
        "readme",
        "note",
        "notes",
        "description",
        "descriptions",
        "calibration",
        "calibrations",
        "setting",
        "settings",
        "info",
        "information",
        "about",
        "instructions",
        "legend",
    }
)
_WORD = re.compile(r"[a-z]+")
_UNIT_MARK = re.compile(r"[%/°µ]|^[(\[].*[)\]]$")


def _blank(value: Value) -> bool:
    return isinstance(value, str) and not value.strip()


def _valued(value: Value) -> bool:
    return looks_valued(value) if isinstance(value, str) else not isinstance(value, bool)


@dataclass(frozen=True)
class Candidate:
    """A table a sheet may hold: a header within its first rows over rows of readings.

    Attributes:
        header_row: The zero-based row the header starts at.
        header_rows: How many rows the header takes: names, or group labels over names.
        units: Whether a units row stands below the header.
        left: The zero-based first column.
        right: The zero-based last column.
        last_row: The zero-based last row of readings.
        timed: Whether a column reads as times.
        header: The header cells across the columns, a two-row header's joined.
        groups: Expanded group labels for a two-row header.
        unit_cells: The units row's cells, when there is one.
    """

    header_row: int
    header_rows: HeaderRows
    units: bool
    left: int
    right: int
    last_row: int
    timed: bool
    header: tuple[str, ...]
    unit_cells: tuple[str, ...] | None
    groups: tuple[str, ...] | None
    across: bool = False
    unnamed: bool = False
    readings: int = 0
    review_quality: bool = False

    @property
    def data_start(self) -> int:
        """Return the zero-based row below the header and its units row."""
        return self.header_row + self.header_rows + self.units


class SheetCells:
    """One worksheet's cells, read for the tables they hold."""

    def __init__(self, grid: Grid) -> None:
        self.grid = grid
        self.height = len(grid.rows)
        self.width = grid.offset + max((len(row) for row in grid.rows), default=0)
        self.spans: dict[int, list[tuple[int, int, int]]] = {}
        for (top, first), (bottom, last) in grid.merges:
            self.spans.setdefault(top, []).append((first, last, bottom))

    def value(self, row: int, column: int) -> Value:
        """Return one cell's value, ``""`` when it is empty or past the sheet."""
        cells = self.grid.rows[row] if 0 <= row < self.height else []
        index = column - self.grid.offset
        return cells[index] if 0 <= index < len(cells) else ""

    def filled(self, row: int) -> list[int]:
        """Return the zero-based columns of one row's non-blank cells."""
        if not 0 <= row < self.height:
            return []
        offset = self.grid.offset
        return [offset + i for i, value in enumerate(self.grid.rows[row]) if not _blank(value)]

    def _data_like(self, row: int, columns: list[int]) -> bool:
        valued = sum(_valued(self.value(row, column)) for column in columns)
        return valued > 0 and DATA_SHARE * valued >= len(columns)

    def _names(self, row: int) -> bool:
        filled = self.filled(row)
        return len(filled) >= 2 and not self._data_like(row, filled)

    def _grouping(self, row: int) -> bool:
        return any(
            (last > first or bottom > row) and not _blank(self.value(row, first))
            for first, last, bottom in self.spans.get(row, ())
        )

    def _unitish(self, row: int, names: int, left: int, right: int) -> bool:
        filled = self.filled(row)
        named = {p for header in range(names, row) for p in self.filled(header)}
        if not filled or len(filled) > len(named):
            return False
        if any(not left <= column <= right for column in filled):
            return False
        values = [self.value(row, column) for column in filled]
        if not all(isinstance(value, str) for value in values):
            return False
        tokens = [shown(value) for value in values]
        if any(len(token) > UNIT_TOKEN_CHARS or looks_valued(token) for token in tokens):
            return False
        marked = sum(bool(_UNIT_MARK.search(t)) or marks_units_row(t) for t in tokens)
        return 2 * marked >= len(tokens)

    def groups(self, top: int, left: int, right: int) -> list[str]:
        """Return a group row's labels across the columns, each merged label over its span."""
        labels = [shown(self.value(top, column)) for column in range(left, right + 1)]
        for first, last, _ in self.spans.get(top, ()):
            if left <= first <= right:
                for column in range(first + 1, min(last, right) + 1):
                    labels[column - left] = labels[first - left]
        return labels

    def data_rows(self, start: int, left: int, right: int) -> tuple[list[int], bool, int, int]:
        """Return the rows of readings from ``start``, whether a row ended them, and their span.

        A row of readings with cells beside the columns widens them to its cells. The
        rows end at the first that reads as a header of its own, or that holds cells
        beside the columns and no readings within them.
        """
        rows = []
        for row in range(start, self.height):
            filled = self.filled(row)
            if not filled:
                continue
            if len(filled) >= 2 and not self._data_like(row, filled):
                return rows, True, left, right
            inside = [column for column in filled if left <= column <= right]
            if len(inside) < len(filled):
                if not self._data_like(row, inside):
                    return rows, True, left, right
                left, right = min(left, filled[0]), max(right, filled[-1])
            rows.append(row)
        return rows, False, left, right

    def _timed(self, header: tuple[str, ...], rows: list[int], left: int) -> bool:
        for position, name in enumerate(header):
            cells = [(row, shown(self.value(row, left + position))) for row in rows[:TIMED_ROWS]]
            filled = [(row, text) for row, text in cells if text]
            if filled and type_time(position, name, filled, ".", None) is not None:
                return True
        return False

    def table(self, top: int, rows: HeaderRows, *, checked: bool = True) -> Candidate | None:
        """Return the table whose header starts at ``top`` and takes ``rows`` rows.

        Checked, the table must have rows of readings below it: the first and three of
        its first four reading as data, and four of them unless the sheet ends first.
        """
        names = top + rows - 1
        columns = sorted({column for row in range(top, names + 1) for column in self.filled(row)})
        if not columns:
            return None
        left, right = columns[0], columns[-1]
        units = self._unitish(names + 1, top, left, right)
        start = names + 1 + units
        first = next((row for row in range(start, self.height) if self.filled(row)), None)
        if first is not None:
            spread = self.filled(first)
            left, right = min(left, spread[0]), max(right, spread[-1])
        data, ended, left, right = self.data_rows(start, left, right)
        if checked:
            run = data[:DATA_RUN]
            like = [self._data_like(row, self.filled(row)) for row in run]
            short = ended and len(data) < DATA_RUN
            if short and rows == 1 and data:
                next_header = next(
                    (n for n in range(data[-1] + 1, self.height) if self.filled(n)), None
                )
                if next_header is not None and (
                    self.grid.rows[next_header] == self.grid.rows[top]
                    or (
                        next_header > data[-1] + 1
                        and named_header([shown(v) for v in self.grid.rows[next_header]])
                        and named_header([shown(v) for v in self.grid.rows[top]])
                    )
                ):
                    short = False
            if not run or not like[0] or sum(like) < len(run) - (len(run) == DATA_RUN) or short:
                return None
        header = tuple(shown(self.value(names, column)) for column in range(left, right + 1))
        groups = None
        if rows == 2:
            groups = tuple(self.groups(top, left, right))
            header = tuple(combine(group, name) for group, name in zip(groups, header, strict=True))
        unit_cells = None
        if units:
            unit_cells = tuple(shown(self.value(names + 1, c)) for c in range(left, right + 1))
        last = data[-1] if data else start - 1
        timed = self._timed(header, data, left)
        return Candidate(
            top,
            rows,
            units,
            left,
            right,
            last,
            timed,
            header,
            unit_cells,
            groups,
            readings=len(data),
            review_quality=quality_signal(
                header, ([shown(self.value(r, c)) for c in range(left, right + 1)] for r in data)
            ),
        )

    def chosen(self, top: int) -> Candidate:
        """Return the table a person's header row gives, read without the data check."""
        rows: HeaderRows = 2 if self._grouping(top) and self._names(top + 1) else 1
        table = self.table(top, rows, checked=False)
        assert table is not None
        return table

    def _block(self, top: int) -> list[Candidate]:
        if self._grouping(top) and self._names(top + 1):
            return [c for c in (self.table(top, 2),) if c is not None]
        if not self._names(top):
            return []
        below = top + 1
        header = self.filled(top)
        loose = self._names(below) and not self._unitish(below, top, header[0], header[-1])
        if not loose:
            return [c for c in (self.table(top, 1),) if c is not None]
        two, one = self.table(top, 2), self.table(below, 1)
        found = [c for c in (two, one) if c is not None]
        return found if len(header) < len(self.filled(below)) else found[::-1]

    def candidates(self) -> tuple[Candidate, ...]:
        """Return the sheet's tables in row order, including those below notes."""
        found: list[Candidate] = []
        row = 0
        while row < self.height:
            block = self._block(row)
            if not block:
                row += 1
                continue
            found.extend(block)
            row = max(candidate.last_row for candidate in block) + 1
        if not any(c.timed for c in found):
            for top in range(self.height):
                first = self.grid.rows[top]
                left = time_row(first)
                if left is None or not all(looks_valued(shown(v)) for v in first[left + 1 :]):
                    continue
                source = grid_matrix(self.grid, top)
                if source:
                    found.append(
                        Candidate(
                            top,
                            1,
                            False,
                            source.left,
                            self.width - 1,
                            self.height - 1,
                            True,
                            source.header,
                            None,
                            None,
                            True,
                        )
                    )
                break
        if (
            not found
            and self.height >= 2
            and self.width >= 2
            and len(self.filled(0)) == self.width
            and all(_blank(value) or _valued(value) for row in self.grid.rows for value in row)
        ):
            found.append(
                Candidate(
                    0,
                    1,
                    False,
                    0,
                    self.width - 1,
                    self.height - 1,
                    False,
                    unnamed_header(self.width),
                    None,
                    None,
                    unnamed=True,
                )
            )
        return tuple(sorted(found, key=lambda candidate: candidate.header_row))

    def empty(self) -> bool:
        """Return whether the sheet has no non-blank cell."""
        return not any(self.filled(row) for row in range(self.height))

    def text_share(self) -> tuple[int, int]:
        """Return how many of the sheet's non-blank cells are text, and how many are values."""
        text = valued = 0
        for cells in self.grid.rows:
            for value in cells:
                if not _blank(value):
                    valued += _valued(value)
                    text += not _valued(value)
        return text, valued


@dataclass(frozen=True)
class SheetSurvey:
    """One sheet of a workbook and the tables it may hold.

    Attributes:
        name: The sheet's name.
        kind: ``worksheet``, ``chart`` or ``other``.
        hidden: Whether the workbook hides it.
        rows: Its rows from row 1 to its last.
        columns: Its columns from column A to its last.
        unlikely: Why it is unlikely to hold run data: ``name`` for a readme, notes,
            description, calibration or settings name, ``text`` for a few rows of mostly
            text and no times, ``empty``, or ``unreadable`` with ``refusal``.
        candidates: The tables it may hold, top down.
        refusal: The refusal that kept a worksheet from being read.
    """

    name: str
    kind: SheetKind
    hidden: bool
    rows: int
    columns: int
    unlikely: Unlikely | None
    candidates: tuple[Candidate, ...]
    refusal: LayoutRefusal | None = None

    @property
    def primary(self) -> Candidate | None:
        """Return the table to draft from: the timed one with the most rows, else the first."""
        timed = [c for c in self.candidates if c.timed]
        if not timed:
            return self.candidates[0] if self.candidates else None
        return max(timed, key=lambda c: (c.last_row - c.data_start, -c.header_row))

    @property
    def signature(self) -> tuple[object, ...] | None:
        """Return what sheets of one layout share: the primary table's header and units."""
        table = self.primary
        return (
            None
            if table is None
            else (table.header_rows, table.header, table.unit_cells, table.across)
        )


def _unlikely(name: str, cells: SheetCells, candidates: tuple[Candidate, ...]) -> Unlikely | None:
    words = _WORD.findall(name.casefold())
    pairs = {f"{a}{b}" for a, b in zip(words, words[1:], strict=False)}
    if _UNLIKELY_WORDS & ({*words} | pairs):
        return "name"
    if cells.empty():
        return "empty"
    if any(c.timed for c in candidates) or cells.height > FEW_ROWS:
        return None
    text, valued = cells.text_share()
    return "text" if text >= 2 * valued else None


@dataclass(frozen=True)
class Survey:
    """A workbook's sheets in its order, each with the tables it may hold."""

    sheets: tuple[SheetSurvey, ...]

    def sheet(self, name: str) -> SheetSurvey | None:
        """Return the sheet named ``name``, if the workbook has one."""
        return next((sheet for sheet in self.sheets if sheet.name == name), None)

    def groups(self) -> list[list[str]]:
        """Return each set of two or more worksheets whose tables share header and units."""
        shared: dict[tuple[object, ...], list[str]] = {}
        for sheet in self.sheets:
            if sheet.signature is not None:
                shared.setdefault(sheet.signature, []).append(sheet.name)
        return [names for names in shared.values() if len(names) > 1]

    def likely(self) -> list[SheetSurvey]:
        """Return the sheets with a table and no reason against them, visible ones first."""
        found = [sheet for sheet in self.sheets if sheet.primary and sheet.unlikely is None]
        return sorted(found, key=lambda sheet: sheet.hidden)

    def default(self) -> SheetSurvey | None:
        """Return the sheet to draft from: prefer visible sheets with the most timed readings."""
        likely = self.likely()
        timed = [sheet for sheet in likely if sheet.primary and sheet.primary.timed]
        tabled = [sheet for sheet in self.sheets if sheet.primary]
        if timed and any(s.primary and s.primary.across for s in timed):

            def weight(sheet: SheetSurvey) -> tuple[bool, int]:
                table = sheet.primary
                assert table is not None
                size = (
                    table.right - table.left
                    if table.across
                    else table.last_row - table.data_start + 1
                )
                return not sheet.hidden, size

            return max(timed, key=weight)
        return next(iter(timed or likely or tabled), None)


def _surveyed(grids: Grids, name: str, hidden: bool) -> SheetSurvey:
    try:
        cells = SheetCells(grids.read(name))
    except LayoutRefusal as exc:
        # A copy: the raised one holds the whole workbook through its traceback.
        refusal = LayoutRefusal(exc.code, str(exc), exc.context)
        return SheetSurvey(name, "worksheet", hidden, 0, 0, "unreadable", (), refusal)
    candidates = cells.candidates()
    unlikely = _unlikely(name, cells, candidates)
    return SheetSurvey(name, "worksheet", hidden, cells.height, cells.width, unlikely, candidates)


def survey_workbook(data: bytes, first: str | None = None, *, stop: Event | None = None) -> Survey:
    """Return every sheet of a workbook with the tables it may hold.

    A worksheet that cannot be read is reported with its refusal, not read. The sheet
    ``first`` names is read before the others, so a bound counted across the sheets
    never keeps it from being read.

    Raises:
        LayoutRefusal: When the archive or its workbook part is past a bound or cannot
            be read.
    """
    grids = Grids(data, first)
    sheets = []
    for entry in grids.sheets:
        if stop and stop.is_set():
            raise CancelledError
        if entry.kind == "worksheet":
            sheets.append(_surveyed(grids, entry.name, entry.hidden))
        else:
            sheets.append(SheetSurvey(entry.name, entry.kind, entry.hidden, 0, 0, None, ()))
    return Survey(tuple(sheets))
