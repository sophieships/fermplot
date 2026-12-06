"""Rewrite an export as its skeleton and refuse one a misread could leak from."""

from __future__ import annotations

import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from decimal import localcontext
from typing import TYPE_CHECKING

from skeleton_layout import Layout, detect_delimiter, find_layout, is_key, kind, split_key
from skeleton_reading import (
    BOMS,
    DELIMITERS,
    READING_CODECS,
    SPACE,
    SPACED_RE,
    Record,
    SkeletonRefused,
    decode,
    split_records,
)
from skeleton_status import infer_status_words
from skeleton_values import NumberColumn, has_word_character

if TYPE_CHECKING:
    from skeleton_set import SetPlan


@dataclass
class Report:
    """The text the skeleton kept, by role, in file order."""

    kept: list[tuple[str, str]] = field(default_factory=list)
    elapsed: dict[int, str] = field(default_factory=dict)

    def keep(self, role: str, text: str) -> None:
        """Record one piece of kept text."""
        if text.strip(SPACE):
            self.kept.append((role, text))


@dataclass
class Skeleton:
    """The rewritten file, its codec and the text it kept."""

    data: bytes
    codec: str
    report: Report


@dataclass
class Table:
    """The cells and layout to plan, with the original header and any workbook rules."""

    cells: list[list[str]]
    layout: Layout
    headers: Sequence[object]
    values: set[str]
    kept_rows: Sequence[int] | None = None
    cell_kind: Callable[[int, int], str] | None = None
    accepts_shift: Callable[[dict[str, str]], bool] | None = None


@dataclass
class DelimitedExport:
    """A parsed delimited export with the field formatting needed to write it back."""

    data: bytes
    codec: str
    bom: bytes
    delimiter: str
    records: list[Record]
    table: Table

    @classmethod
    def read(cls, data: bytes) -> DelimitedExport:
        """Read the records and find the table's layout."""
        text, codec, bom = decode(data)
        delimiter = detect_delimiter(text)
        records = split_records(text, delimiter)
        layout = find_layout(records)
        headers = [] if layout.header is None else [c.value for c in records[layout.header].cells]
        cells = [[cell.value.strip(SPACE) for cell in record.cells] for record in records]
        table = Table(cells, layout, headers, set(input_values(cells, layout)))
        return cls(data, codec, bom, delimiter, records, table)

    def render(self, planned: list[list[str]], report: Report) -> Skeleton:
        """Write the planned cells and refuse the file if a reader can recover a value."""
        out: list[str] = []
        for row, record in enumerate(self.records):
            cells = []
            for column, cell in enumerate(record.cells):
                lead, core, trail = SPACED_RE.fullmatch(cell.value).groups()
                if not core:
                    cells.append(cell.raw)
                    continue
                value = lead + planned[row][column] + trail
                cells.append('"' + value.replace('"', '""') + '"' if cell.quoted else value)
            out.append(self.delimiter.join(cells) + record.terminator)
        data = self.bom + "".join(out).encode(self.codec)
        kept = [text for _, text in report.kept]
        line = first_survivor(self.data, data, self.codec, kept)
        if line is not None:
            raise SkeletonRefused(
                f"line {line}: a value could survive; could not be skeletonized safely"
            )
        return Skeleton(data, self.codec, report)


def skeletonize(
    data: bytes,
    *,
    mask_headers: bool = False,
    seed: int | None = None,
    keep_tokens: Sequence[str] = (),
) -> Skeleton:
    """Return the skeleton of a delimited export."""
    from skeleton_set import SetPlan

    source = DelimitedExport.read(data)
    shared = SetPlan([source.table], random.Random(seed), mask_headers, keep_tokens)
    return source.render(*plan(source.table, shared))


def unmarked(data: bytes) -> bytes:
    """Return the bytes after any byte order mark."""
    return next((data[len(bom) :] for bom, _ in BOMS if data.startswith(bom)), data)


def first_survivor(source: bytes, skeleton: bytes, codec: str, kept: list[str]) -> int | None:
    """Return the line of the first input field a reader could still find in the skeleton.

    Every codec that decodes both files is tried with every delimiter. Outside the kept
    text, a field equal to its input field may hold no word character, and under the
    chosen codec no skeleton field may hold a non-ASCII one: every replacement is ASCII.
    """
    for reading in dict.fromkeys((codec, *READING_CODECS)):
        try:
            texts = [unmarked(data).decode(reading) for data in (source, skeleton)]
        except UnicodeDecodeError:
            continue
        shown = {text.encode(codec).decode(reading, errors="ignore") for text in kept}
        pieces = sorted(shown | set(kept), key=len, reverse=True)
        for delimiter in DELIMITERS:
            before, after = (split_records(text, delimiter) for text in texts)
            for line in range(min(len(before), len(after))):
                old = before[line].cells
                for position, cell in enumerate(after[line].cells):
                    value = cell.value
                    same = position < len(old) and value == old[position].value
                    for piece in pieces:
                        value = value.replace(piece, "") if piece else value
                    copied = has_word_character(value) if same else not value.isascii()
                    if copied and (same or reading == codec):
                        return line + 1
    return None


def preamble_end(layout: Layout) -> int:
    """Return the first row of the header: its group labels when it has them."""
    return layout.groups if layout.groups is not None else layout.header or 0


def plan_preamble(
    table: Sequence[Sequence[str]], layout: Layout
) -> tuple[dict[tuple[int, int], tuple[str, str] | None], list[str]]:
    """Return how each filled preamble cell is rewritten, and the preamble's values.

    A cell maps to its kept key and its value, to itself as a kept key with no value,
    or to None when the whole cell is a value.
    """
    preamble: dict[tuple[int, int], tuple[str, str] | None] = {}
    values: list[str] = []
    for row in range(preamble_end(layout)):
        filled = [i for i, core in enumerate(table[row]) if core]
        for position, column in enumerate(filled):
            core = table[row][column]
            split = split_key(core) if kind(core) == "text" else None
            if position == 0 and split:
                preamble[(row, column)] = split
                values.append(split[1].strip(SPACE))
            elif position == 0 and len(filled) > 1 and kind(core) == "text" and is_key(core):
                preamble[(row, column)] = (core, "")
            else:
                preamble[(row, column)] = None
                values.append(core)
    return preamble, values


def input_values(table: Sequence[Sequence[str]], layout: Layout) -> list[str]:
    """Return every value of a table of stripped cells: its preamble values and table cells."""
    values = plan_preamble(table, layout)[1]
    for row in range(layout.data_start, len(table)):
        values += [core for core in table[row] if core]
    return values


def header_texts(table: Sequence[Sequence[str]], layout: Layout) -> set[str]:
    """Return the text of every header and group label cell, which a masked cell never takes."""
    rows = [row for row in (layout.groups, layout.header) if row is not None]
    return {core for row in rows for core in table[row] if core}


def plan(source: Table, shared: SetPlan) -> tuple[list[list[str]], Report]:
    """Return each stripped cell's replacement, row by row, and the text kept.

    Status words, units and preamble keys are kept. Header and group cells are kept
    unless masked. Status inference uses the whole table even when fewer rows are written.
    """
    with localcontext() as context:
        context.prec = shared.precision
        return _plan(source, shared)


def _plan(source: Table, shared: SetPlan) -> tuple[list[list[str]], Report]:
    table, layout = source.cells, source.layout
    elapsed = shared.elapsed_columns(source)
    report = Report(elapsed=elapsed)
    preamble = plan_preamble(table, layout)[0]
    first_header = preamble_end(layout)
    rows = range(len(table)) if source.kept_rows is None else source.kept_rows
    inferred = infer_status_words(table, layout.data_start, source.cell_kind)
    columns: dict[int, list[str]] = {}
    for row in rows:
        if row < layout.data_start:
            continue
        for column, core in enumerate(table[row]):
            if core and (column not in elapsed or core not in shared.elapsed):
                columns.setdefault(column, []).append(core)

    preamble_numbers = NumberColumn(shared.rng, shared.exclude)
    numbers = {}
    for column, tokens in sorted(columns.items()):
        numbers[column] = NumberColumn(shared.rng, shared.exclude)
        numbers[column].prepare([t for t in tokens if kind(t) == "number"])

    def replace(value: str, row: int, column: int) -> str:
        core = value.strip(SPACE)
        if row >= layout.data_start and column in elapsed and core in shared.elapsed:
            return shared.elapsed[core]
        if source.cell_kind is None or source.cell_kind(row, column) == "text":
            repeated = inferred.get(column, ()) if row >= layout.data_start else ()
            folded = core.strip().casefold()
            if folded and (folded in shared.markers or core in repeated):
                report.keep("status word", core)
                return value
        category = kind(core)
        if category == "number":
            return (preamble_numbers if row < first_header else numbers[column]).get(core)
        if category == "time":
            for role, text in shared.shifter.kept(core):
                report.keep(role, text)
            return shared.shifter.shifted[core]
        if category == "text":
            return shared.text(core, report)
        report.keep("unchanged cell", core)
        return core

    kept_roles = {layout.groups: "group label", layout.header: "header", layout.units: "units"}
    planned: list[list[str]] = []
    for row in rows:
        new_row = []
        for column, core in enumerate(table[row]):
            role = kept_roles.get(row)
            if not core:
                new = core
            elif role == "units" or (role is not None and not shared.mask_headers):
                report.keep(role, core)
                new = core
            elif role is not None:
                new = shared.text(core)
            elif row < first_header:
                split = preamble[(row, column)]
                if split is None:
                    new = replace(core, row, column)
                else:
                    prefix, value = split
                    report.keep("preamble key", prefix.rstrip(" :=\t") or prefix)
                    new = prefix + (replace(value, row, column) if value else "")
            else:
                new = replace(core, row, column)
            new_row.append(new)
        planned.append(new_row)
    return planned, report
