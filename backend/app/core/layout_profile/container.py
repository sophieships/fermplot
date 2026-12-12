"""Turning a delimited export into numbered rows and finding its declared header."""

from __future__ import annotations

import codecs
import csv
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass

from app.core.layout_profile.blocks import Blocks
from app.core.layout_profile.grammar import (
    MAX_COLUMNS,
    DelimitedContainer,
    Delimiter,
    LayoutProfile,
    Selection,
)
from app.core.layout_profile.refusal import (
    LAYOUT_BLOCK_ABSENT,
    LAYOUT_BLOCK_REPEATED,
    LAYOUT_BLOCK_UNDECLARED,
    LAYOUT_HEADER_CELL_UNNAMED,
    LAYOUT_HEADER_NOT_FOUND,
    LAYOUT_SEVERAL_SERIES,
    REPORTED_ROW_LIMIT,
    LayoutRefusal,
    bound_refusal,
    echo,
    listed_rows,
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
        data_end: The row index past the last data row: the end of the read block.
        block_start: The row index of the read block's marker line.
        series_rows: Each read block's series, marker row index and count of data rows
            that hold a non-blank cell, in file order.
        blocks: All declared blocks, including those left unread, in file order.
    """

    lines: list[str]
    delimiter: str
    header_index: int
    units: list[str] | None
    data_start: int
    header_rows: int = 1
    data_end: int | None = None
    block_start: int | None = None
    series_rows: tuple[tuple[str, int, int], ...] = ()
    blocks: tuple[Block, ...] = ()

    @property
    def total_rows(self) -> int:
        """Return the number of physical lines."""
        return len(self.lines)

    def rows(self, width: int, unselected: Selection) -> Iterator[tuple[int, list[str] | None]]:
        """Yield each data row's index with its cells, or None for a blank row.

        Every cell is text that only the executor checks, so ``unselected`` changes nothing.
        """
        return data_rows(self.lines, self.data_start, self.delimiter, width, self.data_end)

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
        """Return the read block's own preamble and the rows outside it, else nothing."""
        if self.block_start is None or self.data_end is None:
            return {}
        return {
            "preamble_rows": self.header_index - self.block_start,
            "rows_outside_block": self.total_rows - (self.data_end - self.block_start),
            "block_sample": self._block_sample(),
        }

    def _block_sample(self) -> list[dict[str, object]]:
        assert self.block_start is not None and self.data_end is not None
        read = {start for _, start, _ in self.series_rows}
        positions = set(range(min(REPORTED_ROW_LIMIT, self.total_rows)))
        positions.update(
            range(self.header_index, min(self.data_start + REPORTED_ROW_LIMIT, self.data_end))
        )
        blocks = iter(self.blocks)
        block = next(blocks, None)
        sample: list[dict[str, object]] = []
        for index in sorted(positions):
            while block is not None and index >= block.end:
                block = next(blocks, None)
            inside = block if block is not None and index >= block.start else None
            scope = "outside"
            if inside:
                scope = "other" if inside.start in read else "unread"
                if inside.start == self.block_start:
                    scope = "selected"
            sample.append(
                {
                    "row": index + 1,
                    "cells": [
                        echo(cell)
                        for cell in loose_cells(self.lines[index], self.delimiter)[:MAX_COLUMNS]
                    ],
                    "scope": scope,
                    "marker": inside.marker if inside else None,
                }
            )
        return sample


def require_one_series(series_rows: Sequence[tuple[str, int, int]]) -> None:
    """Refuse a file with more than one read block under a profile that selects none.

    Raises:
        LayoutRefusal: ``layout_several_series`` at the second read block's marker.
    """
    if len(series_rows) < 2:
        return
    (first, first_index, _), (second, index, _) = series_rows[:2]
    raise LayoutRefusal(
        LAYOUT_SEVERAL_SERIES,
        f"Row {index + 1} starts the block of series {echo(second)!r} after "
        f"{echo(first)!r} in row {first_index + 1}, and the profile selects none",
        {
            "row": index + 1,
            "row_index": index,
            "value": echo(second),
            "first_row": first_index + 1,
            "first_value": echo(first),
        },
    )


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


def _find_header(
    lines: list[str], find: tuple[str, ...], delimiter: str, block: Block | None = None
) -> int:
    width = len(find)
    near: tuple[int, list[str]] | None = None
    rows = range(len(lines)) if block is None else range(block.start + 1, block.end)
    within = {} if block is None else {"marker": echo(block.marker)}
    for index in rows:
        cells = loose_cells(lines[index], delimiter)
        _check_width(cells, index)
        if _is_header(cells, find):
            return index
        trimmed = [cell.strip() for cell in cells]
        if near is None and len(trimmed) > width and tuple(trimmed[:width]) == find:
            near = (index, cells)
    if near is not None:
        index, cells = near
        raise _unnamed_cell(index, cells, width, **within)
    where = "" if block is None else f" in the block {echo(block.marker)!r}"
    raise LayoutRefusal(
        LAYOUT_HEADER_NOT_FOUND,
        f"No row's trimmed cells equal the profile's header{where}",
        {
            "header": [echo(cell) for cell in find[:REPORTED_HEADER_LIMIT]],
            "header_count": width,
            "rows_searched": len(rows),
            **within,
        },
    )


def _refuse_repeated(
    lines: list[str],
    header: int,
    data_start: int,
    find: tuple[str, ...],
    delimiter: str,
    end: int | None = None,
) -> None:
    repeats = [
        index
        for index in range(data_start, len(lines) if end is None else end)
        if _is_header(loose_cells(lines[index], delimiter), find)
    ]
    if repeats:
        raise repeated_header([header, *repeats])


def _unnamed_cell(index: int, cells: list[str], width: int, **within: object) -> LayoutRefusal:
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
            **within,
        },
    )


def _tokenize_header_strictly(lines: list[str], index: int, delimiter: str, width: int) -> None:
    next(data_rows(lines, index, delimiter, width))


@dataclass(frozen=True)
class Block:
    """A marker line and the lines below it, to an empty line, the next marker or the end.

    Attributes:
        marker: The declared marker its first line holds.
        start: The row index of the marker line.
        end: The row index past its last line.
    """

    marker: str
    start: int
    end: int


def find_blocks(lines: list[str], delimiter: str, markers: frozenset[str]) -> list[Block]:
    """Return the file's blocks in order, every line with a non-blank cell inside one.

    A marker line's first cell, trimmed, is a declared marker, and its other cells are blank.
    Only an empty line, whitespace at most, ends a block; a line of blank cells stays in it.

    Raises:
        LayoutRefusal: ``layout_block_undeclared`` at the first line with a non-blank cell
            that is neither a marker line nor below one in its block.
    """
    found: list[Block] = []
    opened: tuple[str, int] | None = None
    for index, line in enumerate(lines):
        cells = [cell.strip() for cell in loose_cells(line, delimiter)]
        _check_width(cells, index)
        blank = not any(cells)
        marker = None if blank or any(cells[1:]) or cells[0] not in markers else cells[0]
        if opened is not None and (not line.strip() or marker is not None):
            found.append(Block(opened[0], opened[1], index))
            opened = None
        if marker is not None:
            opened = (marker, index)
        elif not blank and opened is None:
            text = echo(next(cell for cell in cells if cell))
            raise LayoutRefusal(
                LAYOUT_BLOCK_UNDECLARED,
                f"Row {index + 1} starts a block the profile does not declare: {text!r}",
                {"row": index + 1, "row_index": index, "value": text},
            )
    if opened is not None:
        found.append(Block(opened[0], opened[1], len(lines)))
    return found


def _declared_blocks(found: Sequence[Block], blocks: Blocks) -> dict[str, Block]:
    starts: dict[str, list[int]] = {}
    for block in found:
        starts.setdefault(block.marker, []).append(block.start)
    absent = sorted(blocks.markers() - starts.keys())
    if absent:
        raise LayoutRefusal(
            LAYOUT_BLOCK_ABSENT,
            f"No line marks the block {echo(absent[0])!r}",
            {"marker": echo(absent[0])},
        )
    for read in blocks.read:
        indices = starts[read.marker]
        if len(indices) > 1:
            rows = [index + 1 for index in indices[:REPORTED_ROW_LIMIT]]
            raise LayoutRefusal(
                LAYOUT_BLOCK_REPEATED,
                f"Rows {listed_rows(rows, len(indices))} mark the read block {echo(read.marker)!r}",
                {"marker": echo(read.marker), "rows": rows, "row_count": len(indices)},
            )
    read = {block.marker for block in blocks.read}
    return {block.marker: block for block in found if block.marker in read}


def _structure(
    lines: list[str],
    profile: LayoutProfile,
    delimiter: str,
    find: tuple[str, ...],
    block: Block | None,
) -> tuple[int, list[str] | None, int]:
    width = len(find)
    end = len(lines) if block is None else block.end
    header_index = _find_header(lines, find, delimiter, block)
    _tokenize_header_strictly(lines, header_index, delimiter, width)
    start = header_index + 1
    units = None
    if profile.units == "row_below_header" and start < end:
        units = next(data_rows(lines, start, delimiter, width))[1]
        if units is None:
            units = [""] * width
        start += 1
    _refuse_repeated(lines, header_index, start, find, delimiter, end)
    return header_index, units, start


def read_table(data: bytes, profile: LayoutProfile, container: DelimitedContainer) -> Table:
    """Decode the file, bound it and find the header and units rows the profile declares.

    Under blocks, every line belongs to a declared block, and every read block holds its
    header and tokenizes strictly; the table is the block of the series read.

    Raises:
        LayoutRefusal: When the file exceeds a bound, does not decode, holds a NUL character,
            has no header that tokenizes strictly, or holds the header at more than one row;
            under blocks, also when a line, a declared block or a read block's rows do not fit.
    """
    delimiter = DELIMITERS[container.delimiter]
    find = profile.read_header()
    text = decode(data, container.encoding)
    lines = split_lines(text)
    if NUL in text:
        cells = ((index, loose_cells(line, delimiter)) for index, line in enumerate(lines))
        refusal = nul_refusal(cells, find)
        if refusal is not None:
            raise refusal
    if profile.blocks is None:
        header_index, units, start = _structure(lines, profile, delimiter, find, None)
        return Table(
            lines=lines,
            delimiter=delimiter,
            header_index=header_index,
            units=units,
            data_start=start,
        )
    found = find_blocks(lines, delimiter, profile.blocks.markers())
    located = _declared_blocks(found, profile.blocks)
    chosen = profile.read_block()
    series: list[tuple[str, int, int]] = []
    picked: tuple[Block, int, list[str] | None, int] | None = None
    for read in sorted(profile.blocks.read, key=lambda item: located[item.marker].start):
        block = located[read.marker]
        own = read.header or profile.header.find
        header_index, units, start = _structure(lines, profile, delimiter, own, block)
        rows = data_rows(lines, start, delimiter, len(own), block.end)
        series.append((read.label, block.start, sum(cells is not None for _, cells in rows)))
        if read == chosen:
            picked = (block, header_index, units, start)
    assert picked is not None
    block, header_index, units, start = picked
    return Table(
        lines=lines,
        delimiter=delimiter,
        header_index=header_index,
        units=units,
        data_start=start,
        data_end=block.end,
        block_start=block.start,
        series_rows=tuple(series),
        blocks=tuple(found),
    )


def data_rows(
    lines: list[str], start: int, delimiter: str, width: int, end: int | None = None
) -> Iterator[tuple[int, list[str] | None]]:
    """Yield each row index from ``start`` to ``end`` with its cells, or None for a blank row.

    Raises:
        LayoutRefusal: ``csv_parse_invalid`` when a row does not tokenize, a quoted field
            spans lines, or a non-blank row's field count differs from the header's.
    """
    reader = csv.reader(iter(lines[start:end]), delimiter=delimiter, strict=True)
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
