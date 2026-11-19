"""Find the delimiter, header, units row and preamble of an export."""

from __future__ import annotations

import re
import sys
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from skeleton_reading import DELIMITERS, SPACE, Cell, Record, split_records
from skeleton_times import time_match
from skeleton_values import has_word_character, parse_number


KEY_RE = re.compile(
    r"(?P<key>[^:=]*[^\W\d_][^:=]*?)(?P<sep>[ \t]*[:=][ \t]*)(?P<value>.+)", re.DOTALL
)
UNIT_CELL_RE = re.compile(r"[\[(]?\s*[\w°%µ/·*^.\-²³]+(?: [\w°%µ/·*^.\-²³]+)?\s*[\])]?")
UNIT_MARKERS = re.compile(
    r"[°%µ/\[\]()²³]|^(?:h|hr|min|s|sec|d|rpm|mL|L|g|mg|ug|mV|V|bar|mbar|Pa|kPa|K|C|F|ppm|-)$"
)
MAX_KEY_LENGTH = 60
DELIMITER_SAMPLE = 2000


@dataclass
class Layout:
    """Where the header, its group labels, units row, preamble and table rows are."""

    header: int | None
    units: int | None
    data_start: int
    groups: int | None = None


def is_cleanly_split(cell: Cell, delimiter: str) -> bool:
    """Tell whether a field holds no other delimiter outside quotes or a number."""
    if cell.quoted and '"' not in cell.raw[1:-1].replace('""', ""):
        return True
    others = [char for char in DELIMITERS if char != delimiter]
    return is_data_cell(cell) or not any(char in cell.raw for char in others)


def detect_delimiter(text: str) -> str:
    """Pick the delimiter whose table rows have the fewest fields holding another delimiter.

    Table rows are those with a number or time; a delimiter giving none loses. Ties go to
    the steadiest field count, then the most numbers and times.
    """
    best, best_score = ",", (False, -sys.maxsize, 0, 0)
    for delimiter in DELIMITERS:
        records = split_records(text, delimiter)[:DELIMITER_SAMPLE]
        counts = Counter(len(record.cells) for record in records if len(record.cells) > 1)
        table = [record.cells for record in records if any(map(is_data_cell, record.cells))]
        score = (
            bool(table),
            -sum(not is_cleanly_split(cell, delimiter) for cells in table for cell in cells),
            max(counts.values(), default=0),
            sum(is_data_cell(cell) for cells in table for cell in cells),
        )
        if score > best_score:
            best, best_score = delimiter, score
    return best


def kind(token: str) -> str:
    """Classify a stripped cell as empty, symbol, number, time or text."""
    if not token:
        return "empty"
    if not has_word_character(token):
        return "symbol"
    if parse_number(token):
        return "number"
    if time_match(token):
        return "time"
    return "text"


def is_data_cell(cell: Cell) -> bool:
    """Tell whether a field holds a number, timestamp or duration."""
    return kind(cell.value.strip(SPACE)) in ("number", "time")


def is_units_row(record: Record) -> bool:
    """Tell whether every filled field of a text record looks like a unit."""
    values = [cell.value.strip(SPACE) for cell in record.cells if cell.value.strip(SPACE)]
    return bool(values) and all(
        len(value) <= 12 and UNIT_CELL_RE.fullmatch(value) and UNIT_MARKERS.search(value)
        for value in values
    )


def filled_count(record: Record) -> int:
    """Count the fields of a record that hold something."""
    return sum(bool(cell.value.strip(SPACE)) for cell in record.cells)


def find_layout(records: Sequence[Record]) -> Layout:
    """Find the header, units row and preamble.

    A header candidate is an all-text record followed, after an optional units record,
    by a data record of the same width filling no more fields (a blank first header
    field counts as filled: an index column). The header is the candidate with the most
    number and time fields below it before the next one, the lowest on a tie. Without
    one the whole file is table.
    """
    rows = [index for index, record in enumerate(records) if filled_count(record)]
    values = [sum(map(is_data_cell, record.cells)) for record in records]
    data = [count > 0 for count in values]
    candidates: list[tuple[int, int | None]] = []
    units_rows: set[int] = set()
    for position, index in enumerate(rows):
        record = records[index]
        if data[index] or index in units_rows:
            continue
        following = rows[position + 1 : position + 3]
        units = None
        if (
            len(following) == 2
            and not data[following[0]]
            and len(records[following[0]].cells) == len(record.cells)
            and is_units_row(records[following[0]])
        ):
            units, following = following[0], following[1:]
        if not following or not data[following[0]]:
            continue
        below = records[following[0]]
        index_column = not record.cells[0].value.strip(SPACE) and below.cells[0].value.strip(SPACE)
        width = filled_count(record) + bool(index_column)
        if len(below.cells) == len(record.cells) and filled_count(below) <= width:
            candidates.append((index, units))
            if units is not None:
                units_rows.add(units)
    best: tuple[int, int | None] | None = None
    best_count = -1
    for position, (header, units) in enumerate(candidates):
        end = candidates[position + 1][0] if position + 1 < len(candidates) else len(records)
        count = sum(values[header:end])
        if count >= best_count:
            best, best_count = (header, units), count
    if best is None:
        return Layout(header=None, units=None, data_start=0)
    header, units = best
    return Layout(header=header, units=units, data_start=(header if units is None else units) + 1)


def is_key(text: str) -> bool:
    """Tell whether preamble text can be kept as a key: short text holding no digit."""
    return len(text) <= MAX_KEY_LENGTH and not any(char.isdigit() for char in text)


def split_key(text: str) -> tuple[str, str] | None:
    """Split `Key: value` text into the kept prefix and the value, or return None."""
    match = KEY_RE.fullmatch(text)
    if not match or not is_key(match.group("key")):
        return None
    return match.group("key") + match.group("sep"), match.group("value")
