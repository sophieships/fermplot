"""The scan of one worksheet part: its extent, bounded as it grows, and what calamine hides.

The scan reads cells where calamine does: ``c`` elements directly in a ``row`` directly in
``sheetData``, matched by local name whatever their namespace. Any other placement of a
row, a cell or a cell's value refuses, and every cell names its own reference, so the
extent the scan bounds is never smaller than the range calamine builds.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from functools import cache

from app.core.layout_profile.grammar import MAX_COLUMNS
from app.core.layout_profile.refusal import bound_refusal, echo
from app.core.layout_profile.xlsx_bounds import Tally, check, check_area, integer, invalid

_REFERENCE = re.compile(r"([A-Z]{1,3})([1-9][0-9]{0,6})", re.ASCII)
_CELL_PARTS = frozenset({"v", "is", "f"})
XML_TRUE = frozenset({"1", "true"})

Position = tuple[int, int]
Handlers = Mapping[str, Callable[..., None]]


def column_letters(column: int) -> str:
    """Return the letters of a zero-based column, ``A`` for 0."""
    letters = ""
    column += 1
    while column:
        column, rest = divmod(column - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


def local_name(name: str) -> str:
    """Return an expat element name without its namespace."""
    return name.rpartition(" ")[2]


@cache
def _column(letters: str) -> int:
    column = 0
    for letter in letters:
        column = column * 26 + ord(letter) - 64
    return column - 1


@dataclass
class SheetFacts:
    """What the sheet's XML says that calamine's values do not.

    Attributes:
        errors: The text of each error cell, by zero-based (row, column).
        uncached: The formula cells with no cached value.
        scaled: Each number cell whose display format scales it, with the format.
        hidden_rows: Zero-based rows marked hidden.
        hidden_columns: One byte per readable column, 1 where a hidden span covers it.
        extent: The last row and last column of any cell, so never less than calamine's.
    """

    errors: dict[Position, str] = field(default_factory=dict)
    uncached: set[Position] = field(default_factory=set)
    scaled: dict[Position, str] = field(default_factory=dict)
    hidden_rows: set[int] = field(default_factory=set)
    hidden_columns: bytearray = field(default_factory=lambda: bytearray(MAX_COLUMNS))
    extent: Position | None = None

    def column_hidden(self, column: int) -> bool:
        """Return whether a zero-based column lies in a hidden span."""
        return 0 <= column < MAX_COLUMNS and self.hidden_columns[column] == 1


class SheetScan:
    """Expat handlers that gather one worksheet's facts, refusing as a bound passes."""

    def __init__(self, sheet: str, scaling: dict[int, str], strings: list[int]) -> None:
        self.sheet = sheet
        self.scaling = scaling
        self.strings = strings
        self.shared_text = 0
        self.facts = SheetFacts()
        self.tally = Tally(sheet=sheet)
        self.open: list[str] = []
        self.sheet_data = 0
        self.row = -1
        self.cell: Position | None = None
        self.kind = "n"
        self.style = 0
        self.content = self.formula = self.cached = self.in_value = False
        self.text: list[str] = []

    def handlers(self) -> Handlers:
        """Return the handlers to parse the worksheet part with."""
        return {
            "StartElementHandler": self.start,
            "EndElementHandler": self.end,
            "CharacterDataHandler": self.characters,
        }

    def start(self, name: str, attrs: dict[str, str]) -> None:
        """Place a row, a cell or a cell's value, or count a merge or a hidden span."""
        local = local_name(name)
        parent = self.open[-1] if self.open else ""
        self.open.append(local)
        check("depth", len(self.open), sheet=self.sheet)
        if local == "sheetData":
            self.sheet_data += 1
            self._structure(self.sheet_data == 1, "a second sheetData")
        elif local == "row":
            self._structure(parent == "sheetData", "a row outside sheetData")
            self.tally.add("rows")
            number = attrs.get("r")
            self.row = self.row + 1 if number is None else self._position(number, "a row") - 1
            if attrs.get("hidden") in XML_TRUE:
                self.facts.hidden_rows.add(self.row)
        elif local == "c":
            self._structure(parent == "row", "a cell outside a row")
            self.tally.add("cell_elements")
            self._open_cell(attrs)
        elif self.cell is not None and local in _CELL_PARTS:
            self._structure(parent == "c", f"a {local} nested inside a cell")
            self.content = True
            if local == "f":
                self.formula = True
            else:
                self.cached = True
                self.in_value = local == "v"
                self.text = []
        elif local == "mergeCell":
            self.tally.add("merges")
        elif local == "col" and attrs.get("hidden") in XML_TRUE:
            self.tally.add("column_spans")
            first = self._position(attrs.get("min", "1"), "a column span")
            last = min(self._position(attrs.get("max", str(first)), "a column span"), MAX_COLUMNS)
            if first <= last:
                self.facts.hidden_columns[first - 1 : last] = b"\x01" * (last - first + 1)

    def end(self, name: str) -> None:
        """Close a value or a cell."""
        local = local_name(name)
        self.open.pop()
        if local == "v":
            self.in_value = False
        elif local == "c" and self.cell is not None:
            self._close_cell(self.cell)
            self.cell = None

    def characters(self, data: str) -> None:
        """Keep a cached value's text."""
        if self.in_value:
            self.text.append(data)

    def _position(self, text: str, what: str) -> int:
        number = integer(text, what, sheet=self.sheet)
        if number < 1:
            raise invalid("reference", f"Sheet {self.sheet!r} has {what} at 0", sheet=self.sheet)
        return number

    def _structure(self, holds: bool, found: str) -> None:
        if not holds:
            raise invalid("structure", f"Sheet {self.sheet!r} has {found}", sheet=self.sheet)

    def _open_cell(self, attrs: dict[str, str]) -> None:
        reference = attrs.get("r", "")
        match = _REFERENCE.fullmatch(reference)
        if match is None:
            raise invalid(
                "reference",
                f"Sheet {self.sheet!r} has a cell without a valid reference {echo(reference)!r}",
                sheet=self.sheet,
            )
        letters, digits = match.groups()
        self.cell = (int(digits) - 1, _column(letters))
        self.kind = attrs.get("t", "n")
        self.style = integer(attrs["s"], "a style index", sheet=self.sheet) if "s" in attrs else 0
        self.content = self.formula = self.cached = self.in_value = False

    def _close_cell(self, cell: Position) -> None:
        row, column = cell
        if column >= MAX_COLUMNS:
            raise bound_refusal("columns", MAX_COLUMNS, column + 1, sheet=self.sheet, row=row + 1)
        facts = self.facts
        last_row, last_column = facts.extent or cell
        if facts.extent is None or row > last_row or column > last_column:
            facts.extent = (max(last_row, row), max(last_column, column))
            check_area(self.sheet, facts.extent[0] + 1, facts.extent[1] + 1)
        if not self.content:
            return
        if self.kind == "s" and self.cached:
            index = integer("".join(self.text), "a shared string index", sheet=self.sheet)
            self.shared_text += self.strings[index] if index < len(self.strings) else 0
            check("shared_text", self.shared_text, sheet=self.sheet)
        if self.formula and not self.cached:
            facts.uncached.add(cell)
        elif self.kind == "e":
            facts.errors[cell] = "".join(self.text)
        elif self.kind == "n" and self.style in self.scaling:
            facts.scaled[cell] = self.scaling[self.style]
