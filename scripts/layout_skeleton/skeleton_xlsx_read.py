"""Read the bounded cells, merges, and visibility of one workbook worksheet."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache

from skeleton_reading import SkeletonRefused
from skeleton_xlsx_archive import (
    MAX_COLUMNS,
    XML_TRUE,
    Archive,
    check_bound,
    open_archive,
    read_book,
)
from skeleton_xlsx_values import (
    GENERAL,
    INHERITED,
    SCALES,
    Style,
    Value,
    integer,
    iso_value,
    number_value,
    read_strings,
    read_styles,
    rich_text,
    text_value,
)

Position = tuple[int, int]
Merge = tuple[Position, Position]
CELL_REFERENCE = re.compile(r"([A-Z]{1,3})([1-9][0-9]{0,6})")


def column_letters(column: int) -> str:
    """Return the letters of a zero-based column."""
    letters = ""
    column += 1
    while column:
        column, rest = divmod(column - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


def reference(sheet: str, row: int, column: int) -> str:
    """Return a sheet-qualified cell reference from zero-based coordinates."""
    quoted = sheet.replace("'", "''")
    return f"'{quoted}'!{column_letters(column)}{row + 1}"


@lru_cache(maxsize=MAX_COLUMNS)
def _column(letters: str) -> int:
    number = 0
    for letter in letters:
        number = number * 26 + ord(letter) - 64
    return number - 1


def _position(text: str) -> Position:
    match = CELL_REFERENCE.fullmatch(text)
    if match is None:
        raise SkeletonRefused(f"invalid cell reference {text!r}")
    letters, row = match.groups()
    return int(row) - 1, _column(letters)


@dataclass
class SheetFacts:
    """The worksheet's error and formula cells, number formats, visibility and extent."""

    errors: dict[Position, str] = field(default_factory=dict)
    uncached: set[Position] = field(default_factory=set)
    shown: dict[Position, tuple[str, str]] = field(default_factory=dict)
    hidden_rows: set[int] = field(default_factory=set)
    hidden_columns: bytearray = field(default_factory=lambda: bytearray(MAX_COLUMNS))
    extent: Position | None = None

    def column_hidden(self, column: int) -> bool:
        """Tell whether a zero-based column is hidden."""
        return 0 <= column < MAX_COLUMNS and self.hidden_columns[column] == 1


@dataclass
class Worksheet:
    """A named worksheet with its original coordinates and typed values."""

    hidden: bool
    date1904: bool
    rows: list[list[Value]]
    merges: list[Merge]
    facts: SheetFacts


def _preflight(archive: Archive, member: str) -> tuple[SheetFacts, list[Merge]]:
    facts = SheetFacts()
    merges: list[Merge] = []
    tally: Counter[str] = Counter()
    row = -1

    def opened(path: list[str], attrs: dict[str, str]) -> None:
        nonlocal row
        tag = path[-1]
        if tag == "row" and path[-2:] == ["sheetData", "row"]:
            tally["rows"] += 1
            check_bound("rows", tally["rows"])
            row = integer(attrs["r"], "row") - 1 if "r" in attrs else row + 1
            if row < 0:
                raise SkeletonRefused("a workbook row has reference 0")
            if attrs.get("hidden") in XML_TRUE:
                facts.hidden_rows.add(row)
        elif tag == "c" and path[-3:] == ["sheetData", "row", "c"]:
            tally["cell_elements"] += 1
            check_bound("cell_elements", tally["cell_elements"])
            at = _position(attrs.get("r", ""))
            bottom, right = facts.extent or at
            bottom, right = max(bottom, at[0]), max(right, at[1])
            check_bound("columns", right + 1)
            check_bound("cells", (bottom + 1) * (right + 1))
            facts.extent = bottom, right
        elif tag == "col" and path[-2:] == ["cols", "col"]:
            tally["column_spans"] += 1
            check_bound("column_spans", tally["column_spans"])
            start, end = _column_span(attrs)
            if attrs.get("hidden") in XML_TRUE and start < end:
                facts.hidden_columns[start:end] = b"\x01" * (end - start)
        elif tag == "mergeCell" and path[-2:] == ["mergeCells", "mergeCell"]:
            check_bound("merges", len(merges) + 1)
            first, _, last = attrs.get("ref", "").partition(":")
            merges.append((_position(first), _position(last or first)))

    archive.parse(member, opened)
    return facts, merges


def _column_span(attrs: dict[str, str]) -> tuple[int, int]:
    low = integer(attrs.get("min", "1"), "column span")
    high = integer(attrs.get("max", str(low)), "column span")
    if min(low, high) < 1:
        raise SkeletonRefused("a workbook column span starts or ends at 0")
    return low - 1, min(high, MAX_COLUMNS)


def _style_index(index: str | None) -> int | None:
    return integer(index, "style index") if index is not None else None


class _Cells:
    def __init__(
        self, name: str, sheet: Worksheet, styles: list[Style], strings: list[str]
    ) -> None:
        self.name, self.sheet, self.styles, self.strings = name, sheet, styles, strings
        self.col_styles = [0] * MAX_COLUMNS
        self.row_style: int | None = None
        self.shared_text = 0
        self.cell: Position | None = None
        self.style: int | None = None
        self.kind = "n"
        self.part = ""
        self.formula = False
        self.pieces: list[str] = []

    def _style(self, index: int | None) -> Style:
        return self.styles[index] if index is not None and index < len(self.styles) else GENERAL

    def start(self, path: list[str], attrs: dict[str, str]) -> None:
        tag = path[-1]
        if tag == "c" and path[-3:] == ["sheetData", "row", "c"]:
            self.cell = _position(attrs["r"])
            self.style = _style_index(attrs.get("s"))
            self.kind = attrs.get("t", "n")
            self.formula = False
            self.part = ""
            self.pieces.clear()
        elif tag in ("v", "is", "f") and self.cell is not None and path[-2] == "c":
            self.part = tag
            self.formula = self.formula or tag == "f"
            self.pieces.clear()
        elif tag == "row" and path[-2:] == ["sheetData", "row"]:
            self.row_style = (
                _style_index(attrs.get("s")) if attrs.get("customFormat") in XML_TRUE else None
            )
        elif tag == "col" and path[-2:] == ["cols", "col"] and "style" in attrs:
            first, last = _column_span(attrs)
            self.col_styles[first:last] = [integer(attrs["style"], "style index")] * (last - first)

    def text(self, path: list[str], text: str) -> None:
        if self.cell is None:
            return
        if self.part == "v" and path[-2:] == ["c", "v"]:
            self.pieces.append(text)
        elif self.part == "is" and rich_text(path):
            self.pieces.append(text)

    def end(self, path: list[str]) -> None:
        if path[-3:] == ["sheetData", "row", "c"] and self.cell is not None:
            row, column = self.cell
            value = self._value(row, column)
            if isinstance(value, str) and "\0" in value:
                raise SkeletonRefused(f"{reference(self.name, row, column)} holds a NUL character")
            self.sheet.rows[row][column] = value
            self.cell = None

    def _value(self, row: int, column: int) -> Value:
        text = "".join(self.pieces)
        kind = self.kind
        facts = self.sheet.facts
        where = reference(self.name, row, column)
        cached = self.part == "v" and (
            kind == "str" or (kind not in ("inlineStr", "is") and bool(text.strip()))
        )
        if self.formula and not cached:
            facts.uncached.add((row, column))
            return ""
        if self.part == "is" or (cached and kind == "str"):
            return text_value(text)
        if not cached:
            return ""
        if kind == "s":
            index = integer(text, "shared string index")
            if index >= len(self.strings):
                raise SkeletonRefused(f"{where}: shared string {index} is missing")
            value = self.strings[index]
            self.shared_text += len(value)
            check_bound("shared_text", self.shared_text)
            return value
        if kind == "b":
            return text != "0"
        if kind == "e":
            facts.errors[row, column] = text
            return ""
        if kind == "d":
            return iso_value(text)
        if kind != "n":
            raise SkeletonRefused(f"{where}: unknown cell type {kind!r}")
        effective = self.style if self.style is not None else self.row_style
        shown = self._style(self.col_styles[column] if effective is None else effective)
        if shown.scales:
            facts.shown[row, column] = (shown.code, SCALES)
        elif self.style is None and shown.kind:
            facts.shown[row, column] = (shown.code, INHERITED)
        return number_value(text, self._style(self.style), self.sheet.date1904, where)


def only_worksheet(data: bytes) -> str:
    """Return the only worksheet's name or report the choices."""
    with open_archive(data) as archive:
        book = read_book(archive)
        names = [entry.name for entry in book.sheets if entry.part.kind == "worksheet"]
    if len(names) == 1:
        return names[0]
    listed = ", ".join(repr(name) for name in names) or "none"
    raise SkeletonRefused(f"pass --sheet NAME to choose a worksheet: {listed}")


def read_worksheet(data: bytes, name: str) -> Worksheet:
    """Read one named worksheet after bounding its archive parts and actual cell extent."""
    with open_archive(data) as archive:
        book = read_book(archive)
        entry = next((entry for entry in book.sheets if entry.name == name), None)
        if entry is None:
            raise SkeletonRefused(f"the workbook has no sheet named {name!r}")
        member = entry.part.target
        if entry.part.kind != "worksheet" or member is None:
            raise SkeletonRefused(f"sheet {name!r} does not name a worksheet part")
        parts = [part for part in (book.styles, book.strings) if part is not None]
        archive.check_parts([*book.parts, *parts, member])
        facts, merges = _preflight(archive, member)
        bottom, right = facts.extent or (-1, -1)
        rows: list[list[Value]] = [[""] * (right + 1) for _ in range(bottom + 1)]
        sheet = Worksheet(entry.hidden, book.date1904, rows, merges, facts)
        styles, strings = read_styles(archive, book.styles), read_strings(archive, book.strings)
        cells = _Cells(name, sheet, styles, strings)
        archive.parse(member, cells.start, cells.end, cells.text)
        return sheet
