"""Turning a delimited export into numbered rows and finding its declared header."""

from __future__ import annotations

import codecs
import csv
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass

from app.core.layout_profile.grammar import (
    MAX_COLUMNS,
    DelimitedContainer,
    Delimiter,
    LayoutProfile,
)
from app.core.layout_profile.refusal import (
    LAYOUT_HEADER_CELL_UNNAMED,
    LAYOUT_HEADER_NOT_FOUND,
    LayoutRefusal,
    bound_refusal,
    echo,
    repeated_header,
)
from app.core.layout_profile.workbook_cells import Cell, cell_text
from app.core.parse_refusal_codes import CSV_PARSE_INVALID

MAX_BYTES = 50 * 1024 * 1024
# Equal to csv.field_size_limit()'s default, so no field of a bounded line overflows it.
MAX_LINE_CHARS = 131_072
REPORTED_HEADER_LIMIT = 20
NUL = "\x00"

_CODECS = {"utf-8": "utf-8-sig", "utf-16": "utf-16", "cp1252": "cp1252", "latin-1": "latin-1"}
DELIMITERS: dict[Delimiter, str] = {"comma": ",", "semicolon": ";", "tab": "\t", "pipe": "|"}


@dataclass(frozen=True)
class Table:
    """The physical lines of a file and where its header, units and data rows are.

    Attributes:
        lines: Every line of the decoded file; position ``i`` is row index ``i``.
        delimiter: The declared delimiter character.
        header_index: The row index of the header.
        units: The units row's cells, when the profile declares one and the file has it.
        data_start: The row index of the first row below the header and units.
    """

    lines: list[str]
    delimiter: str
    header_index: int
    units: list[str] | None
    data_start: int
    header_rows: int = 1

    @property
    def total_rows(self) -> int:
        """Return the number of physical lines."""
        return len(self.lines)

    def rows(
        self, width: int, unselected: frozenset[int]
    ) -> Iterator[tuple[int, list[str] | None]]:
        """Yield each data row's index with its cells, or None for a blank row.

        Every cell is text that only the executor checks, so ``unselected`` changes nothing.
        """
        return data_rows(self.lines, self.data_start, self.delimiter, width)

    def flagged(self, index: int, position: int) -> bool:
        """Return False: a delimited cell is text and holds no error value."""
        return False

    def sample_row(self, index: int, cells: Sequence[Cell]) -> list[str]:
        """Return a data row's cells as an inspection's sample shows them: as tokenized."""
        return [cell_text(cell) for cell in cells]

    def where(self, index: int, position: int) -> dict[str, str]:
        """Return nothing: a line and a header position name a delimited cell."""
        return {}

    def descriptor(self, position: int) -> dict[str, str | None]:
        """Return nothing: a delimited channel is named by its header alone."""
        return {}

    def group_unit(self, position: int) -> str | None:
        """Return None: a delimited header has no group labels."""
        return None

    def header_groups(self) -> None:
        """Return None: a delimited header has no group row."""
        return None

    def accounting(self) -> dict[str, object]:
        """Return nothing beyond the executor's own accounting."""
        return {}


def decode(data: bytes, encoding: str) -> str:
    """Return the file's text in one grammar encoding, a UTF-8 BOM dropped.

    Raises:
        LayoutRefusal: When the file exceeds the byte bound or does not decode.
    """
    if len(data) > MAX_BYTES:
        raise bound_refusal("bytes", MAX_BYTES, len(data))
    if encoding == "utf-16" and not data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        raise LayoutRefusal(
            CSV_PARSE_INVALID,
            "The file declared as UTF-16 does not start with a byte-order mark",
            {"failure": "decode", "encoding": encoding, "offset": 0},
        )
    try:
        return data.decode(_CODECS[encoding])
    except UnicodeDecodeError as exc:
        raise LayoutRefusal(
            CSV_PARSE_INVALID,
            f"The file is not {encoding} text at byte {exc.start}",
            {"failure": "decode", "encoding": encoding, "offset": exc.start},
        ) from exc


def split_lines(text: str) -> list[str]:
    """Return the text's lines, split at CRLF, CR and LF.

    Raises:
        LayoutRefusal: When a line exceeds the line bound.
    """
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if lines[-1] == "":
        lines.pop()
    for index, line in enumerate(lines):
        if len(line) > MAX_LINE_CHARS:
            raise bound_refusal("line_chars", MAX_LINE_CHARS, len(line), row=index + 1)
    return lines


def loose_cells(line: str, delimiter: str) -> list[str]:
    """Return one line's cells, tokenized without the data rows' strict quoting."""
    return next(csv.reader([line], delimiter=delimiter), [])


def _check_width(cells: Sequence[str], index: int) -> None:
    if len(cells) > MAX_COLUMNS:
        raise bound_refusal("columns", MAX_COLUMNS, len(cells), row=index + 1)


def _is_header(cells: Sequence[str], find: tuple[str, ...]) -> bool:
    return tuple(cell.strip() for cell in cells) == find


def nul_refusal(
    rows: Iterable[tuple[int, Sequence[str]]], find: tuple[str, ...]
) -> LayoutRefusal | None:
    """Return the refusal of the first cell holding a NUL character, which no stored text can.

    A cell below the header is named by its column's header text, any other by its position.
    """
    header_index: int | None = None
    for index, cells in rows:
        position = next((p for p, cell in enumerate(cells) if NUL in cell), None)
        if position is None:
            if header_index is None and _is_header(cells, find):
                header_index = index
            continue
        context: dict[str, object] = {
            "failure": "nul_character",
            "row": index + 1,
            "row_index": index,
            "column_position": position,
        }
        if header_index is not None and position < len(find):
            context["column"] = find[position]
        return LayoutRefusal(
            CSV_PARSE_INVALID,
            f"Row {index + 1} holds a NUL character in cell {position + 1}",
            context,
        )
    return None


def _find_header(lines: list[str], find: tuple[str, ...], delimiter: str) -> int:
    width = len(find)
    near: tuple[int, list[str]] | None = None
    for index, line in enumerate(lines):
        cells = loose_cells(line, delimiter)
        _check_width(cells, index)
        if _is_header(cells, find):
            return index
        trimmed = [cell.strip() for cell in cells]
        if near is None and len(trimmed) > width and tuple(trimmed[:width]) == find:
            near = (index, cells)
    if near is not None:
        index, cells = near
        raise _unnamed_cell(index, cells, width)
    raise LayoutRefusal(
        LAYOUT_HEADER_NOT_FOUND,
        "No row's trimmed cells equal the profile's header",
        {
            "header": [echo(cell) for cell in find[:REPORTED_HEADER_LIMIT]],
            "header_count": width,
            "rows_searched": len(lines),
        },
    )


def _refuse_repeated(
    lines: list[str], header: int, data_start: int, find: tuple[str, ...], delimiter: str
) -> None:
    repeats = [
        index
        for index in range(data_start, len(lines))
        if _is_header(loose_cells(lines[index], delimiter), find)
    ]
    if repeats:
        raise repeated_header([header, *repeats])


def _unnamed_cell(index: int, cells: list[str], width: int) -> LayoutRefusal:
    return LayoutRefusal(
        LAYOUT_HEADER_CELL_UNNAMED,
        f"Row {index + 1} starts with the profile's header, but header cell "
        f"{width + 1} ({echo(cells[width])!r}) is not named in it",
        {
            "row": index + 1,
            "row_index": index,
            "column_position": width,
            "value": echo(cells[width]),
            "header_cells": len(cells),
            "profile_cells": width,
        },
    )


def _tokenize_header_strictly(lines: list[str], index: int, delimiter: str, width: int) -> None:
    next(data_rows(lines, index, delimiter, width))


def read_table(data: bytes, profile: LayoutProfile, container: DelimitedContainer) -> Table:
    """Decode the file, bound it and find the header and units rows the profile declares.

    Raises:
        LayoutRefusal: When the file exceeds a bound, does not decode, holds a NUL character,
            has no header that tokenizes strictly, or holds the header at more than one row.
    """
    delimiter = DELIMITERS[container.delimiter]
    width = len(profile.header.find)
    text = decode(data, container.encoding)
    lines = split_lines(text)
    if NUL in text:
        cells = ((index, loose_cells(line, delimiter)) for index, line in enumerate(lines))
        refusal = nul_refusal(cells, profile.header.find)
        if refusal is not None:
            raise refusal
    header_index = _find_header(lines, profile.header.find, delimiter)
    _tokenize_header_strictly(lines, header_index, delimiter, width)
    start = header_index + 1
    units = None
    if profile.units == "row_below_header" and start < len(lines):
        units = next(data_rows(lines, start, delimiter, width))[1]
        if units is None:
            units = [""] * width
        start += 1
    _refuse_repeated(lines, header_index, start, profile.header.find, delimiter)
    return Table(
        lines=lines, delimiter=delimiter, header_index=header_index, units=units, data_start=start
    )


def data_rows(
    lines: list[str], start: int, delimiter: str, width: int
) -> Iterator[tuple[int, list[str] | None]]:
    """Yield each row index from ``start`` with its cells, or None for a blank row.

    Raises:
        LayoutRefusal: ``csv_parse_invalid`` when a row does not tokenize, a quoted field
            spans lines, or a non-blank row's field count differs from the header's.
    """
    reader = csv.reader(iter(lines[start:]), delimiter=delimiter, strict=True)
    index = start - 1
    while True:
        consumed = reader.line_num
        try:
            cells = next(reader)
        except StopIteration:
            return
        except csv.Error as exc:
            raise LayoutRefusal(
                CSV_PARSE_INVALID,
                f"Row {index + 2} does not tokenize: {exc}",
                {"failure": "tokenize", "row": index + 2, "detail": echo(str(exc))},
            ) from exc
        index += 1
        if reader.line_num - consumed != 1:
            raise LayoutRefusal(
                CSV_PARSE_INVALID,
                f"Row {index + 1} holds a quoted field that spans lines",
                {"failure": "line_break_in_field", "row": index + 1},
            )
        _check_width(cells, index)
        if all(not cell.strip() for cell in cells):
            yield index, None
            continue
        if len(cells) != width:
            raise LayoutRefusal(
                CSV_PARSE_INVALID,
                f"Row {index + 1} has {len(cells)} fields; the header has {width}",
                {
                    "failure": "field_count",
                    "row": index + 1,
                    "fields": len(cells),
                    "header_fields": width,
                },
            )
        yield index, cells
