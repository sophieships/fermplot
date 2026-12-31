"""The scan of one worksheet part: its extent, bounded as it grows, and what calamine hides.

The scan reads cells where calamine does: ``c`` elements directly in a ``row`` directly in
``sheetData``, matched by local name whatever their namespace. Any other placement of a
row, a cell or a cell's value refuses, and every cell names its own reference, so the
extent the scan bounds is never smaller than the range calamine builds.

Calamine takes a cell's value from its last child and reads a number, a shared string
index, a boolean or an error from the first run of raw text in ``v``, so the scan does the
same and refuses a ``v`` whose text calamine would read differently. A number calamine
converts to a date, a time or a duration refuses here when the conversion would fail or
give a substitute.
"""

from __future__ import annotations

import math
import re
from array import array
from collections import defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from functools import cache
from typing import NamedTuple
from xml.parsers.expat import XMLParserType

from app.core.layout_profile.grammar import MAX_COLUMNS
from app.core.layout_profile.refusal import LayoutRefusal, bound_refusal, echo
from app.core.layout_profile.xlsx_bounds import Tally, check, check_area, integer, invalid
from app.core.parse_refusal_codes import NON_FINITE_VALUE

_REFERENCE = re.compile(r"([A-Z]{1,3})([1-9][0-9]{0,6})", re.ASCII)
_NUMBER = re.compile(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", re.ASCII)
_CELL_PARTS = frozenset({"v", "is", "f"})
_RAW_TEXT_KINDS = frozenset({"n", "s", "b", "e"})
_INLINE_KINDS = frozenset({"inlineStr", "is"})
SERIAL_LIMIT = 2_957_004
_MS_PER_DAY = 86_400_000
KIND_RANK = {"": 0, "duration": 1, "date": 2}
XML_TRUE = frozenset({"1", "true"})
SCALES = "which scales the stored number"
INHERITED = "set on its row or column, which the reader does not apply to the stored number"

Position = tuple[int, int]
Handlers = Mapping[str, Callable[..., None] | bool]


class Style(NamedTuple):
    """A cell style's number format as Excel shows it and as calamine converts it.

    Attributes:
        code: The format code.
        scales: Whether the format shows a number other than the stored one.
        kind: ``date`` or ``duration`` when calamine may convert a number in this style
            to one, else empty.
    """

    code: str
    scales: bool = False
    kind: str = ""


GENERAL = Style("General")


def _rank(style: Style) -> int:
    return KIND_RANK[style.kind]


def style_reads(styles: list[Style]) -> list[Style]:
    """Return, for each cell style, the style its stored numbers are checked against."""
    zero = styles[0] if styles else GENERAL
    return [max(style, zero, key=_rank) for style in styles]


def column_letters(column: int) -> str:
    """Return the letters of a zero-based column, ``A`` for 0."""
    letters = ""
    column += 1
    while column:
        column, rest = divmod(column - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


def reference(sheet: str, row: int, column: int) -> str:
    """Return a cell's reference with its sheet, ``'Vessel 1'!C24`` for zero-based (23, 2)."""
    quoted = sheet.replace("'", "''")
    return f"'{quoted}'!{column_letters(column)}{row + 1}"


def local_name(name: str) -> str:
    """Return an expat element name without its namespace."""
    return name.rpartition(" ")[2]


@cache
def _column(letters: str) -> int:
    column = 0
    for letter in letters:
        column = column * 26 + ord(letter) - 64
    return column - 1


def _matches_export(serial: float, millis: int, unix_epoch: int, fmt: str | None) -> bool:
    # Adding the Excel offset to a negative Unix time can lose several low
    # bits. Reproduce that conversion without widening the gap tolerance.
    unix_seconds = (millis - unix_epoch * _MS_PER_DAY) / 1_000
    converted = unix_seconds / 86_400 + unix_epoch
    if fmt is None:
        return serial == converted
    days = millis / _MS_PER_DAY
    return any(
        serial == float(format(v, fmt)) for v in (days, math.nextafter(days, serial), converted)
    )


@dataclass
class SheetFacts:
    """What the sheet's XML says that calamine's values do not.

    Attributes:
        errors: The text of each error cell, by zero-based (row, column).
        uncached: The formula cells with no cached value.
        shown: Each number cell Excel shows other than as its stored number, with the
            format and why.
        dates: Numeric dates before calamine rounds them, by physical column then row.
        hidden_rows: Zero-based rows marked hidden.
        hidden_columns: One byte per readable column, 1 where a hidden span covers it.
        extent: The last row and last column of any cell, so never less than calamine's.
    """

    errors: dict[Position, str] = field(default_factory=dict)
    uncached: dict[Position, str] = field(default_factory=dict)
    shown: dict[Position, tuple[str, str]] = field(default_factory=dict)
    dates: dict[int, array[float]] = field(default_factory=lambda: defaultdict(lambda: array("d")))
    hidden_rows: set[int] = field(default_factory=set)
    hidden_columns: bytearray = field(default_factory=lambda: bytearray(MAX_COLUMNS))
    extent: Position | None = None

    def column_hidden(self, column: int) -> bool:
        """Return whether a zero-based column lies in a hidden span."""
        return 0 <= column < MAX_COLUMNS and self.hidden_columns[column] == 1

    def submillisecond(
        self, column: int, first: int, second: int, *, date1904: bool, duplicate: bool = False
    ) -> bool:
        """Return whether two distinct Excel dates are less than a millisecond apart."""
        dates = self.dates.get(column)
        if dates is None or max(first, second) >= len(dates):
            return False
        a, b = dates[first], dates[second]
        gap = abs(b - a)
        if not 0 < gap < 1 / _MS_PER_DAY:
            return False
        # A collision proves the dates lost their distinction even at a rounding boundary.
        if duplicate:
            return True
        # Each serial can round by half an ulp, even for an exact 1 ms interval.
        if gap >= 1 / _MS_PER_DAY - max(math.ulp(a), math.ulp(b)):
            return False
        # Require both dates to match the same whole-millisecond export format.
        start, end = round(a * _MS_PER_DAY), round(b * _MS_PER_DAY)
        unix_epoch = 24_107 if date1904 else 25_569
        return abs(end - start) != 1 or not any(
            _matches_export(a, start, unix_epoch, fmt) and _matches_export(b, end, unix_epoch, fmt)
            for fmt in (None, ".15g", ".16g")
        )


class SheetScan:
    """Expat handlers that gather one worksheet's facts, refusing as a bound passes."""

    def __init__(
        self, sheet: str, styles: list[Style], reads: list[Style], strings: list[int]
    ) -> None:
        self.sheet = sheet
        self.styles = styles
        self.reads = reads
        self.strings = strings
        self.shared_text = 0
        self.facts = SheetFacts()
        self.tally = Tally(sheet=sheet)
        self.zero = self._style(0)
        self.column_styles = array("l", [0]) * MAX_COLUMNS
        self.open: list[str] = []
        self.sheet_data = 0
        self.row = -1
        self.row_style: int | None = None
        self.cell: Position | None = None
        self.kind = "n"
        self.own: int | None = None
        self.effective = 0
        self.formula = self.cached = self.in_value = False
        self.text: list[str] = []
        self.text_end: int | None = None
        self.position: Callable[[], int]

    def handlers(self) -> Handlers:
        """Return the handlers to parse the worksheet part with, its text unbuffered.

        Unbuffered text makes a reference inside a value its own run.
        """
        return {
            "StartElementHandler": self.start,
            "EndElementHandler": self.end,
            "CharacterDataHandler": self.characters,
            "CommentHandler": self.markup,
            "ProcessingInstructionHandler": self.markup,
            "StartCdataSectionHandler": self.markup,
            "buffer_text": False,
        }

    def bind(self, parser: XMLParserType) -> None:
        """Read byte positions from ``parser``."""
        self.position = lambda: parser.CurrentByteIndex

    def start(self, name: str, attrs: dict[str, str]) -> None:
        """Place a row, a cell or a cell's value, or count a merge or a column span."""
        local = local_name(name)
        parent = self.open[-1] if self.open else ""
        self.open.append(local)
        check("depth", len(self.open), sheet=self.sheet)
        self._structure(not self.in_value, "an element inside a cell value")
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
            styled = "s" in attrs and attrs.get("customFormat") in XML_TRUE
            self.row_style = self._style_index(attrs["s"]) if styled else None
        elif local == "c":
            self._structure(parent == "row", "a cell outside a row")
            self.tally.add("cell_elements")
            self._open_cell(attrs)
        elif self.cell is not None and local in _CELL_PARTS:
            self._structure(parent == "c", f"a {local} nested inside a cell")
            self.formula = self.formula or local == "f"
            self.cached = False
            self.in_value = local == "v"
            self.text = []
            self.text_end = None
        elif local == "mergeCell":
            self.tally.add("merges")
        elif local == "col":
            self._column_span(attrs)

    def end(self, name: str) -> None:
        """Close a value or a cell."""
        local = local_name(name)
        self.open.pop()
        if local == "f" and self.cell is not None:
            self.expression = "=" + "".join(self.text)
        if local == "v" and self.in_value:
            self._raw_run_ends(self.position())
            self.in_value = False
            held = "".join(self.text).strip() != ""
            self.cached = self.kind == "str" or (held and self.kind not in _INLINE_KINDS)
        elif local == "c" and self.cell is not None:
            self._close_cell(self.cell)
            self.cell = None

    def characters(self, data: str) -> None:
        """Keep a cached value's text, refusing a run calamine would not read with it."""
        if self.cell is not None and self.open[-1] == "f":
            self.text.append(data)
        if self.in_value:
            at = self.position()
            self._raw_run_ends(at)
            self.text_end = at + len(data.encode())
            self.text.append(data)

    def markup(self, *_: object) -> None:
        """Refuse a comment, an instruction or a CDATA section inside a cell value."""
        self._structure(not self.in_value, "markup inside a cell value")

    def _raw_run_ends(self, at: int) -> None:
        if self.kind in _RAW_TEXT_KINDS and self.text_end not in (None, at):
            raise invalid(
                "structure",
                f"Sheet {self.sheet!r} has a reference inside the value of a cell calamine "
                "reads as raw text",
                sheet=self.sheet,
            )

    def _position(self, text: str, what: str) -> int:
        number = integer(text, what, sheet=self.sheet)
        if number < 1:
            raise invalid("reference", f"Sheet {self.sheet!r} has {what} at 0", sheet=self.sheet)
        return number

    def _style_index(self, text: str) -> int:
        return integer(text, "a style index", sheet=self.sheet)

    def _style(self, index: int) -> Style:
        return self.styles[index] if index < len(self.styles) else GENERAL

    def _structure(self, holds: bool, found: str) -> None:
        if not holds:
            raise invalid("structure", f"Sheet {self.sheet!r} has {found}", sheet=self.sheet)

    def _column_span(self, attrs: dict[str, str]) -> None:
        self.tally.add("column_spans")
        first = self._position(attrs.get("min", "1"), "a column span")
        last = min(self._position(attrs.get("max", str(first)), "a column span"), MAX_COLUMNS)
        if first > last:
            return
        if attrs.get("hidden") in XML_TRUE:
            self.facts.hidden_columns[first - 1 : last] = b"\x01" * (last - first + 1)
        if "style" in attrs:
            style = array("l", [self._style_index(attrs["style"])])
            self.column_styles[first - 1 : last] = style * (last - first + 1)

    def _open_cell(self, attrs: dict[str, str]) -> None:
        cell = attrs.get("r", "")
        match = _REFERENCE.fullmatch(cell)
        if match is None:
            raise invalid(
                "reference",
                f"Sheet {self.sheet!r} has a cell without a valid reference {echo(cell)!r}",
                sheet=self.sheet,
            )
        letters, digits = match.groups()
        column = _column(letters)
        self.cell = (int(digits) - 1, column)
        self.kind = attrs.get("t", "n")
        self.own = self._style_index(attrs["s"]) if "s" in attrs else None
        if self.own is not None:
            self.effective = self.own
        elif self.row_style is not None:
            self.effective = self.row_style
        else:
            self.effective = self.column_styles[column] if column < MAX_COLUMNS else 0
        self.formula = self.cached = self.in_value = False

    def _close_cell(self, cell: Position) -> None:
        row, column = cell
        if column >= MAX_COLUMNS:
            raise bound_refusal("columns", MAX_COLUMNS, column + 1, sheet=self.sheet, row=row + 1)
        facts = self.facts
        last_row, last_column = facts.extent or cell
        if facts.extent is None or row > last_row or column > last_column:
            facts.extent = (max(last_row, row), max(last_column, column))
            check_area(self.sheet, facts.extent[0] + 1, facts.extent[1] + 1)
        if self.formula and not self.cached:
            facts.uncached[cell] = self.expression
        if not self.cached:
            return
        text = "".join(self.text)
        if self.kind == "s":
            index = integer(text, "a shared string index", sheet=self.sheet)
            self.shared_text += self.strings[index] if index < len(self.strings) else 0
            check("shared_text", self.shared_text, sheet=self.sheet)
        elif self.kind == "e":
            facts.errors[cell] = text
        elif self.kind == "n":
            self._number(cell, text)

    def _number(self, cell: Position, text: str) -> None:
        shown = self._style(self.effective)
        if shown.scales:
            self.facts.shown[cell] = (shown.code, SCALES)
        elif self.own is None and shown.kind:
            self.facts.shown[cell] = (shown.code, INHERITED)
        if self.own is None:
            return
        read = self.reads[self.own] if self.own < len(self.reads) else self.zero
        if not read.kind:
            return
        number = float(text) if _NUMBER.fullmatch(text) else math.nan
        floor = 0.0 if read.kind == "date" else -SERIAL_LIMIT
        if not floor <= number < SERIAL_LIMIT:
            where = reference(self.sheet, *cell)
            rule = f"cannot be shown in the {read.kind} format {echo(read.code)!r}"
            raise LayoutRefusal(
                NON_FINITE_VALUE,
                f"Cell {where} ({echo(text)!r}) {rule}",
                {
                    "sheet": self.sheet,
                    "cell": where,
                    "row": cell[0] + 1,
                    "value": echo(text),
                    "rule": rule,
                },
            )
        if read.kind == "date":
            row, column = cell
            # The header offset is unknown until after the scan. Dense columns of doubles
            # keep these values within the same area bound as the grid, even for sparse rows.
            dates = self.facts.dates[column]
            if row >= len(dates):
                if row > len(dates):
                    dates.extend(array("d", [math.nan]) * (row - len(dates)))
                dates.append(number)
            else:
                dates[row] = number
