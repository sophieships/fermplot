"""Finding a delimited export's table: its encoding, delimiter, header row and units row."""

from __future__ import annotations

import codecs
import re
from collections import Counter
from dataclasses import dataclass

from app.core.layout_profile.cells import bare_unit
from app.core.layout_profile.container import (
    DELIMITERS,
    data_rows,
    decode,
    loose_cells,
    split_lines,
)
from app.core.layout_profile.grammar import Delimiter, ElapsedUnit, Encoding
from app.core.layout_profile.refusal import LAYOUT_NOT_TABULAR, LayoutRefusal
from app.core.numeric_cells import CellReading, read_cell
from app.core.parse_refusal_codes import CSV_PARSE_INVALID

SAMPLE_LINES = 2_000
DATA_RUN = 4
DATA_SHARE = 3
UNIT_TOKEN_CHARS = 24
TIME_UNITS: dict[str, ElapsedUnit] = {
    **dict.fromkeys(("s", "sec", "secs", "second", "seconds"), "s"),
    **dict.fromkeys(("min", "mins", "minute", "minutes"), "min"),
    **dict.fromkeys(("h", "hr", "hrs", "hour", "hours"), "h"),
    **dict.fromkeys(("d", "day", "days"), "d"),
}
TIMEISH = re.compile(
    r"\d{1,4}[-./]\d{1,2}[-./]\d{1,4}(?:[ T]+\d{1,2}:\d{2}\S*(?: ?[AaPp][Mm])?)?"
    r"|\d+:\d{2}(?::\d{2})?(?:\.\d+)?",
    re.ASCII,
)


@dataclass(frozen=True)
class Sheet:
    """The table a file holds, tokenized as the executor will tokenize it.

    Attributes:
        encoding: The grammar encoding the bytes decode in.
        delimiter: The grammar delimiter that splits them.
        header_index: The zero-based line of the header row.
        header: The header cells, trimmed.
        units: The units row's cells, when the header has one below it.
        rows: Each non-blank data row's zero-based line and cells.
    """

    encoding: Encoding
    delimiter: Delimiter
    header_index: int
    header: tuple[str, ...]
    units: tuple[str, ...] | None
    rows: tuple[tuple[int, list[str]], ...]

    def cells(self, position: int) -> list[tuple[int, str]]:
        """Return one column's line and text in every data row."""
        return [(index, cells[position]) for index, cells in self.rows]


def _not_tabular(message: str, reason: str) -> LayoutRefusal:
    return LayoutRefusal(LAYOUT_NOT_TABULAR, message, {"reason": reason})


def time_unit(text: str) -> ElapsedUnit | None:
    """Return the elapsed unit a unit cell such as ``h`` or ``[min]`` names, or None."""
    token = bare_unit(text)
    return None if token is None else TIME_UNITS.get(token.casefold())


def looks_valued(text: str) -> bool:
    """Return whether a cell reads as a number under either decimal, or looks like a time."""
    token = text.strip()
    if read_cell(token)[0] is CellReading.FINITE:
        return True
    if "," in token and "." not in token:
        if read_cell(token.replace(",", "."))[0] is CellReading.FINITE:
            return True
    return TIMEISH.fullmatch(token) is not None


def _decoded(data: bytes) -> tuple[Encoding, str]:
    if data.startswith(codecs.BOM_UTF8):
        return "utf-8", decode(data, "utf-8")
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return "utf-16", decode(data, "utf-16")
    for encoding in ("utf-8", "cp1252"):
        try:
            return encoding, decode(data, encoding)
        except LayoutRefusal as exc:
            if exc.code != CSV_PARSE_INVALID:
                raise
    return "latin-1", decode(data, "latin-1")


def _delimiter(lines: list[str]) -> tuple[Delimiter, int]:
    sample = [line for line in lines[:SAMPLE_LINES] if line.strip()]
    best: tuple[int, int, Delimiter] | None = None
    for name, char in DELIMITERS.items():
        widths = Counter(len(loose_cells(line, char)) for line in sample)
        spread = [(width * count, width, count) for width, count in widths.items() if width > 1]
        if not spread:
            continue
        _, width, count = max(spread)
        if best is None or (count, width) > best[:2]:
            best = (count, width, name)
    if best is None:
        raise _not_tabular("No delimiter splits the file's lines into columns", "no_delimiter")
    return best[2], best[1]


def _data_like(cells: list[str]) -> bool:
    filled = [cell for cell in cells if cell.strip()]
    valued = sum(looks_valued(cell) for cell in filled)
    return valued > 0 and DATA_SHARE * valued >= len(filled)


def _header(lines: list[str], char: str, width: int) -> int:
    rows = [(index, loose_cells(line, char)) for index, line in enumerate(lines) if line.strip()]
    data = [len(cells) == width and _data_like(cells) for _, cells in rows]
    for start in range(len(rows)):
        run = data[start : start + DATA_RUN]
        if not run[0] or sum(run) < len(run) - (len(run) == DATA_RUN):
            continue
        if start == 0 or len(rows[start - 1][1]) != width:
            break
        return rows[start - 1][0]
    raise _not_tabular("No row of column names sits above rows of numbers", "no_header")


def _unit_like(cells: list[str]) -> bool:
    tokens = [cell.strip() for cell in cells if cell.strip()]
    plain = all(len(token) <= UNIT_TOKEN_CHARS and not looks_valued(token) for token in tokens)
    return bool(tokens) and plain and any(time_unit(token) for token in tokens)


def _units_row(lines: list[str], char: str, width: int, found: int) -> tuple[int, int | None]:
    if found == 0 or not lines[found - 1].strip():
        return found, None
    upper = loose_cells(lines[found - 1], char)
    lower = loose_cells(lines[found], char)
    if len(upper) == width and _unit_like(lower) and not _unit_like(upper):
        return found - 1, found
    return found, None


def read_sheet(data: bytes) -> Sheet:
    """Return the table a delimited export holds.

    Raises:
        LayoutRefusal: ``layout_not_tabular`` when the bytes are not text or hold no
            header above rows of numbers; the executor's container refusals otherwise.
    """
    encoding, text = _decoded(data)
    if "\x00" in text:
        raise _not_tabular("The file holds NUL characters, so it is not text", "nul")
    lines = split_lines(text)
    delimiter, width = _delimiter(lines)
    char = DELIMITERS[delimiter]
    header_index, units_index = _units_row(lines, char, width, _header(lines, char, width))
    rows = data_rows(lines, header_index, char, width)
    header = tuple(cell.strip() for cell in next(rows)[1] or ())
    units = None
    if units_index is not None:
        units = tuple(next(rows)[1] or ())
    body = tuple((index, cells) for index, cells in rows if cells is not None)
    return Sheet(encoding, delimiter, header_index, header, units, body)
