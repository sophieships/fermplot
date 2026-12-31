"""Finding a delimited export's table: its encoding, delimiter, header row and units row."""

from __future__ import annotations

import codecs
from collections import Counter, deque
from collections.abc import Callable, Iterator, Mapping
from concurrent.futures import CancelledError
from dataclasses import dataclass, field
from itertools import islice
from threading import Event

from app.core.layout_profile.across import Matrix, matrix, time_row
from app.core.layout_profile.columns import TimeEncoding
from app.core.layout_profile.container import (
    DELIMITERS,
    decode,
    loose_cells,
    split_lines,
)
from app.core.layout_profile.delimited_rows import data_rows
from app.core.layout_profile.draft_rows import PackedRows
from app.core.layout_profile.grammar import (
    DelimitedContainer,
    Delimiter,
    Encoding,
    UnreadRows,
    WorkbookContainer,
)
from app.core.layout_profile.refusal import (
    LAYOUT_HEADER_ROW_OUT_OF_RANGE,
    LAYOUT_NOT_TABULAR,
    LayoutRefusal,
)
from app.core.layout_profile.sections import (
    STAMP_NAME,
    TIME_NAME,
    Section,
    looks_valued,
    named_header,
    sections,
)
from app.core.layout_profile.units import marks_units_row
from app.core.layout_profile.workbook_cells import shown
from app.core.parse_refusal_codes import CSV_PARSE_INVALID

SAMPLE_LINES = 2_000
DRAFT_ROWS = 2_000
DATA_RUN = 4
DATA_SHARE = 3
UNIT_TOKEN_CHARS = 24


@dataclass(frozen=True)
class Sheet:
    """The table a file holds, tokenized as the executor will tokenize it.

    Attributes:
        container: How the bytes become rows.
        header_index: The zero-based line of the header row, or of a two-row header's names.
        header: The header cells, trimmed.
        units: The units row's cells, when the header has one below it.
        rows: Non-blank rows with zero-based line numbers, limited to the display sample
            when the full table is held in packed columns.
        packed: Replayable columns for larger delimited drafts.
        records: Which record types are measurements and which require confirmation.
        omitted: Original line indices and types of non-measurement records.
        typed: The lines of each header position's cells a workbook stores as numbers.
        times: The time encoding of each column whose stored cell types settle it.
        groups: A two-row header's group label over each position.
        trailing: Each filled row a workbook holds past the table's end, which the
            executor still reads, with its cells' text.
        stray: The rows past the table with a cell outside the table's columns, which the
            executor refuses, or with an error or an uncached formula, whose text the
            proposer does not see.
        label: The text the executor compares with an ``unread_rows`` text in a workbook
            row and position: a typed cell's stored text, an error cell's error text; None
            where it is the cell's text.
        leading: Each filled row a workbook holds above the header, with its cells' text,
            which the executor reads when it finds the header in an earlier row.
    """

    container: DelimitedContainer | WorkbookContainer
    header_index: int
    header: tuple[str, ...]
    units: tuple[str, ...] | None
    rows: tuple[tuple[int, list[str]], ...]
    typed: Mapping[int, frozenset[int]] = field(default_factory=dict)
    times: Mapping[int, TimeEncoding] = field(default_factory=dict)
    groups: tuple[str, ...] | None = None
    trailing: tuple[tuple[int, list[str]], ...] = ()
    stray: frozenset[int] = frozenset()
    label: Callable[[int, int], str] | None = None
    leading: tuple[tuple[int, list[str]], ...] = ()
    end_row: int | None = None
    tables: tuple[tuple[int, int], ...] = ()
    time_axis: int | None = None
    labview: bool = False

    packed: PackedRows | None = None
    records: UnreadRows | None = None
    omitted: tuple[tuple[int, str], ...] = ()
    sections: tuple[Section, ...] = ()
    across: int | None = None

    def all_rows(self) -> Iterator[tuple[int, list[str]]]:
        return iter(self.rows if self.packed is None else self.packed)

    def cells(self, position: int) -> list[tuple[int, str]]:
        """Return one column's line and text in every data row."""
        return [(index, cells[position]) for index, cells in self.rows]

    def matched(self, index: int, cells: list[str], position: int) -> str:
        """Return the text the executor compares with an ``unread_rows`` text in one cell."""
        return self.label(index, position) if self.label else cells[position].strip()


def _not_tabular(message: str, reason: str) -> LayoutRefusal:
    return LayoutRefusal(LAYOUT_NOT_TABULAR, message, {"reason": reason})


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
    if len(lines) > SAMPLE_LINES and not any(
        TIME_NAME.search(s) or STAMP_NAME.search(s) for s in sample
    ):
        start = next(
            (
                i
                for i in range(SAMPLE_LINES, len(lines))
                if TIME_NAME.search(lines[i]) or STAMP_NAME.search(lines[i])
            ),
            None,
        )
        if start is not None:
            sample = lines[start : start + SAMPLE_LINES]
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


def _header(lines: list[str], char: str, width: int, stop: Event | None) -> int:
    def candidates() -> Iterator[tuple[int, bool, bool]]:
        for index, line in enumerate(lines):
            if stop and stop.is_set():
                raise CancelledError
            if line.strip():
                cells = loose_cells(line, char)
                fits = len(cells) == width
                yield index, fits, fits and _data_like(cells)

    first: tuple[str, ...] | None = None
    position = 0
    for index, fits, data in candidates():
        if not fits or data:
            continue
        names = tuple(c.strip() for c in loose_cells(lines[index], char))
        if first == names:
            return position
        if first is None and named_header(names) and index + 1 < len(lines):
            below = loose_cells(lines[index + 1], char)
            if (
                len(below) == width
                and _data_like(below)
                and all(h or not v.strip() for h, v in zip(names, below, strict=True))
            ):
                first, position = names, index
    rows = candidates()
    run = deque(islice(rows, DATA_RUN))
    previous = None
    while run:
        if run[0][2] and sum(r[2] for r in run) >= len(run) - (len(run) == DATA_RUN):
            if previous is None or not previous[1]:
                break
            return previous[0]
        previous = run.popleft()
        if following := next(rows, None):
            run.append(following)
    raise _not_tabular("No row of column names sits above rows of numbers", "no_header")


def header_row_refusal(row: int, rows: int, where: str, **context: object) -> LayoutRefusal:
    """Return the refusal of a chosen header row that is past the table's rows or blank."""
    return LayoutRefusal(
        LAYOUT_HEADER_ROW_OUT_OF_RANGE,
        f"Row {row} of {where} is blank or past its last row, {rows}",
        {"header_row": row, "rows": rows, **context},
    )


def _chosen(lines: list[str], char: str, row: int) -> tuple[int, int]:
    if not 1 <= row <= len(lines) or not lines[row - 1].strip():
        raise header_row_refusal(row, len(lines), "the file")
    return row - 1, len(loose_cells(lines[row - 1], char))


def _unit_like(cells: list[str]) -> bool:
    tokens = [cell.strip() for cell in cells if cell.strip()]
    plain = all(len(token) <= UNIT_TOKEN_CHARS and not looks_valued(token) for token in tokens)
    return bool(tokens) and plain and any(marks_units_row(token) for token in tokens)


def _units_row(lines: list[str], char: str, width: int, found: int) -> tuple[int, int | None]:
    if found == 0 or not lines[found - 1].strip():
        return found, None
    upper = loose_cells(lines[found - 1], char)
    lower = loose_cells(lines[found], char)
    if len(upper) == width and _unit_like(lower) and not _unit_like(upper):
        return found - 1, found
    return found, None


def _record_table(
    lines: list[str], char: str, header_row: int | None, stop: Event | None
) -> tuple[int, int, UnreadRows] | None:
    for index, line in enumerate(lines[:SAMPLE_LINES]):
        if header_row is not None and index + 1 != header_row:
            continue
        header = loose_cells(line, char)
        if len(header) < 2 or header[0].strip().casefold() not in {"type", "record type"}:
            continue
        types = set()
        for entry in islice(lines, index + 1, None):
            if stop and stop.is_set():
                raise CancelledError
            cells = loose_cells(entry, char)
            if cells and (kind := cells[0].strip()) in {"M", "K", "R"}:
                types.add(kind)
                if len(types) == 3:
                    break
        omitted = types.intersection({"K", "R"})
        if not omitted or "M" not in types:
            return None
        rule = UnreadRows(column=0, texts=tuple(sorted(omitted)), reading="M")
        return index, len(header), rule
    return None


def across_sheet(container: DelimitedContainer | WorkbookContainer, source: Matrix) -> Sheet:
    rows = tuple((i, [shown(v) for v in values]) for i, values in source.columns())
    typed = {
        p: frozenset(i for i, value in enumerate(row) if isinstance(value, int | float))
        for p, row in enumerate(source.rows)
    }
    return Sheet(container, source.top, source.header, None, rows, typed=typed, across=source.top)


def _across(lines: list[str], char: str, container: DelimitedContainer, width: int) -> Sheet | None:
    for index, line in enumerate(lines[:SAMPLE_LINES]):
        first = loose_cells(line, char)
        if len(first) != width:
            continue
        left = time_row(first)
        if left is None or not all(looks_valued(t) for t in first[left + 1 :]):
            continue
        if any(len(loose_cells(line, char)) != len(first) for line in lines[index + 1 :]):
            continue
        rows = [cells or [] for _, cells in data_rows(lines, index, char, len(first))]
        source = matrix(rows, 0)
        if source:
            return across_sheet(container, Matrix(index, source.left, source.header, rows))
        break
    return None


def unnamed_header(width: int) -> tuple[str, ...]:
    return tuple(f"Column {p + 1}" for p in range(width))


def _unnamed(
    lines: list[str], char: str, width: int, container: DelimitedContainer
) -> Sheet | None:
    first = loose_cells(lines[0], char)
    if len(first) != width or not all(looks_valued(t) for t in first):
        return None
    if not all(
        all(not t.strip() or looks_valued(t) for t in loose_cells(line, char)) for line in lines[1:]
    ):
        return None
    rows = tuple((i, cells) for i, cells in data_rows(lines, 0, char, width) if cells is not None)
    if len(rows) < 2:
        return None
    return Sheet(container, -1, unnamed_header(width), None, rows)


def _tables(lines: list[str], char: str) -> tuple[tuple[int, int], ...]:
    tops = []
    previous_blank = True
    for i, line in enumerate(lines[:-1]):
        row = loose_cells(line, char)
        if (not tops or previous_blank) and named_header(row) and not _data_like(row):
            below = loose_cells(lines[i + 1], char)
            if len(row) == len(below) and _data_like(below):
                tops.append(i)
        previous_blank = not any(s.strip() for s in row)
    if len(tops) < 2 or len({lines[i].strip() for i in tops}) != len(tops):
        return ()
    return tuple(zip(tops, [*(i - 1 for i in tops[1:]), len(lines)], strict=True))


def read_sheet(
    data: bytes,
    header_row: int | None = None,
    *,
    draft: bool = False,
    header_only: bool = False,
    stop: Event | None = None,
) -> Sheet:
    """Return the table a delimited export holds, its header at ``header_row`` when given.

    For a draft, larger tables keep their complete data in replayable columns.
    Header-only matching checks the same rows and discards their contents.

    Raises:
        LayoutRefusal: ``layout_not_tabular`` when the bytes are not text or hold no
            header above rows of numbers; ``layout_header_row_out_of_range`` when the
            one-based ``header_row`` is blank or past the last line; the executor's
            container refusals otherwise.
    """
    encoding, text = _decoded(data)
    if "\x00" in text:
        raise _not_tabular("The file holds NUL characters, so it is not text", "nul")
    lines = split_lines(text)
    labview = bool(lines and lines[0].startswith("LabVIEW Measurement"))
    if labview:
        heads = [i for i, line in enumerate(lines) if line.startswith("X_Value\t")]
        if (
            len(heads) != 1
            or not any(line.startswith("X_Dimension\tTime") for line in lines)
            or any(line.startswith("Time_Pref\tAbsolute") for line in lines)
        ):
            raise _not_tabular(
                "Export one LabVIEW segment as tab-separated text with elapsed seconds.", "labview"
            )
        header_row = heads[0] + 1
        delimiter: Delimiter = "tab"
        width = len(loose_cells(lines[heads[0]], "\t"))
    else:
        delimiter, width = _delimiter(lines)
    char = DELIMITERS[delimiter]
    container = DelimitedContainer(kind="delimited", encoding=encoding, delimiter=delimiter)
    tables = _tables(lines, char)
    choices = tables if header_row is None else ()
    if tables and header_row is None:
        header_row = tables[0][0] + 1
    records = None
    if table := _record_table(lines, char, header_row, stop):
        header_index, width, records = table
        units_index = None
    elif header_row is None:
        if across := _across(lines, char, container, width):
            return across
        if unnamed := _unnamed(lines, char, width, container):
            return unnamed
        header_index, units_index = _units_row(
            lines, char, width, _header(lines, char, width, stop)
        )
    else:
        header_index, width = _chosen(lines, char, header_row)
        below = lines[header_index + 1] if header_index + 1 < len(lines) else ""
        cells = loose_cells(below, char)
        units_index = header_index + 1 if len(cells) == width and _unit_like(cells) else None

    def trimmed(row: int) -> tuple[str, ...]:
        return tuple(cell.strip() for cell in loose_cells(lines[row], char))

    find = trimmed(header_index)
    matches = [row for row in range(len(lines)) if trimmed(row) == find]
    parts = sections(matches, len(lines), trimmed, units_index is not None)
    if parts:
        header_index = parts[0].header
    end = dict(tables).get(header_index)
    rows = data_rows(lines, header_index, char, width, parts[0].end if parts else end)
    header = tuple(cell.strip() for cell in next(rows)[1] or ())
    if records is not None:
        rows = data_rows(lines, header_index + 1, char, width, records=records)
    units = None
    if units_index is not None:
        units = tuple(next(rows)[1] or ())
    axis = None
    if "X_Value" in header:
        for line in lines[:header_index]:
            fields = loose_cells(line, char)
            if len(fields) > 1 and fields[0] == "X_Dimension" and set(fields[1:]) == {"Time"}:
                axis = header.index("X_Value")
    packed = None
    omitted = []
    body = []
    limit = min(DRAFT_ROWS, 100_000 // width) if draft else len(lines)
    for index, cells in rows:
        if stop and stop.is_set():
            raise CancelledError
        if cells is None or header_only:
            continue
        if records and records.holds(cells[records.column]):
            omitted.append((index, cells[records.column].strip()))
            continue
        if len(body) < limit:
            body.append((index, cells))
            continue
        if packed is None:
            packed = PackedRows(width, stop)
            for i, row in body:
                packed.append(i, row)
        packed.append(index, cells)
    return Sheet(
        container,
        header_index,
        header,
        units,
        tuple(body),
        sections=parts,
        end_row=end,
        tables=choices,
        time_axis=axis,
        labview=labview,
        packed=packed,
        records=records,
        omitted=tuple(omitted),
    )
