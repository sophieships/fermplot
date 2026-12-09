"""Read an export's bytes into records of fields, as written."""

from __future__ import annotations

from dataclasses import dataclass

BOMS = (
    (b"\xef\xbb\xbf", "utf-8"),
    (b"\xff\xfe", "utf-16-le"),
    (b"\xfe\xff", "utf-16-be"),
)
DELIMITERS = ("\t", ";", ",", "|")
SPACE = " \t\n\r\f\v"
READING_CODECS = ("utf-8", "utf-16-le", "utf-16-be", "cp1252")


class SkeletonRefused(Exception):
    """The export cannot be skeletonized safely."""


def spaced_parts(value: str) -> tuple[str, str, str]:
    """Split a cell into leading ASCII whitespace, text and trailing ASCII whitespace."""
    left_trimmed = value.lstrip(SPACE)
    core = left_trimmed.rstrip(SPACE)
    return value[: len(value) - len(left_trimmed)], core, left_trimmed[len(core) :]


@dataclass
class Cell:
    """One field of a record, as written (`raw`) and unquoted (`value`)."""

    raw: str
    quoted: bool
    value: str


@dataclass
class Record:
    """One record of the file and the line ending that closed it."""

    cells: list[Cell]
    terminator: str


def decode(data: bytes) -> tuple[str, str, bytes]:
    """Return the text, the codec and the byte order mark of an export."""
    for bom, codec in BOMS:
        if data.startswith(bom):
            return data[len(bom) :].decode(codec), codec, bom
    candidates = ["utf-8", "cp1252", "latin-1"]
    if 0 in data and len(data) % 2 == 0:
        orders = []
        for codec in ("utf-16-le", "utf-16-be"):
            try:
                text = data.decode(codec)
            except UnicodeDecodeError:
                continue
            breaks = "\n" in text or "\r" in text
            orders.append((breaks, sum(text.count(char) for char in DELIMITERS), codec))
        if orders and max(orders)[:2] > (False, 0):
            candidates.insert(0, max(orders)[2])
    for codec in candidates:
        try:
            text = data.decode(codec)
        except UnicodeDecodeError:
            continue
        if "\x00" in text:
            break
        return text, codec, b""
    raise SkeletonRefused("the file holds NUL characters; save it as UTF-8 text and try again")


def parse_cell(raw: str) -> Cell:
    """Unquote one field if it is wholly enclosed in double quotes."""
    if len(raw) >= 2 and raw[0] == '"' and raw[-1] == '"':
        return Cell(raw, True, raw[1:-1].replace('""', '"'))
    return Cell(raw, False, raw)


def split_records(text: str, delimiter: str) -> list[Record]:
    """Split text into records, honouring double quotes and keeping line endings."""
    records: list[Record] = []
    cells: list[Cell] = []
    start = index = 0
    in_quotes = False
    length = len(text)
    while index < length:
        char = text[index]
        if in_quotes:
            if char == '"':
                if text.startswith('""', index):
                    index += 2
                    continue
                in_quotes = False
            index += 1
        elif char == '"' and index == start:
            in_quotes = True
            index += 1
        elif char == delimiter:
            cells.append(parse_cell(text[start:index]))
            index += 1
            start = index
        elif char in "\r\n":
            end = index + 2 if text.startswith("\r\n", index) else index + 1
            cells.append(parse_cell(text[start:index]))
            records.append(Record(cells, text[index:end]))
            cells = []
            index = start = end
        else:
            index += 1
    if start < length or cells:
        cells.append(parse_cell(text[start:]))
        records.append(Record(cells, ""))
    return records
