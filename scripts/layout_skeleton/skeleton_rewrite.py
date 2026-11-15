"""Rewrite an export as its skeleton and refuse one a misread could leak from."""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from decimal import localcontext

from skeleton_layout import detect_delimiter, find_layout, is_key, kind, split_key
from skeleton_reading import (
    BOMS,
    DELIMITERS,
    READING_CODECS,
    SPACE,
    SPACED_RE,
    SkeletonRefused,
    decode,
    split_records,
)
from skeleton_times import TimeShifter, time_match
from skeleton_values import NumberColumn, TextColumn, has_word_character


@dataclass
class Report:
    """The text the skeleton kept, by role, in file order."""

    kept: list[tuple[str, str]] = field(default_factory=list)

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


def skeletonize(data: bytes, *, mask_headers: bool = False, seed: int | None = None) -> Skeleton:
    """Return the skeleton of a delimited export."""
    with localcontext() as context:
        context.prec = max(context.prec, 2 * max(map(len, data.split()), default=0) + 10)
        skeleton = rewrite(data, mask_headers, random.Random(seed))
    kept = [text for _, text in skeleton.report.kept]
    line = first_survivor(data, skeleton.data, skeleton.codec, kept)
    if line is not None:
        raise SkeletonRefused(
            f"line {line}: a value could survive; could not be skeletonized safely"
        )
    return skeleton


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


def rewrite(data: bytes, mask_headers: bool, rng: random.Random) -> Skeleton:
    """Rewrite an export with every value replaced, recording the text it kept."""
    text, codec, bom = decode(data)
    delimiter = detect_delimiter(text)
    records = split_records(text, delimiter)
    layout = find_layout(records)
    report = Report()

    preamble_plan: dict[tuple[int, int], tuple[str, str] | None] = {}
    values: list[str] = []
    preamble_end = layout.header or 0
    for row in range(preamble_end):
        filled = [i for i, cell in enumerate(records[row].cells) if cell.value.strip(SPACE)]
        for position, column in enumerate(filled):
            core = records[row].cells[column].value.strip(SPACE)
            split = split_key(core) if kind(core) == "text" else None
            if position == 0 and split:
                preamble_plan[(row, column)] = split
                values.append(split[1].strip(SPACE))
            elif position == 0 and len(filled) > 1 and kind(core) == "text" and is_key(core):
                preamble_plan[(row, column)] = (core, "")
            else:
                preamble_plan[(row, column)] = None
                values.append(core)
    columns: dict[int, list[str]] = {}
    for row in range(layout.data_start, len(records)):
        for column, cell in enumerate(records[row].cells):
            core = cell.value.strip(SPACE)
            if core:
                columns.setdefault(column, []).append(core)
                values.append(core)

    exclude = set(values)
    shifter = TimeShifter((core for core in exclude if kind(core) == "time"), rng, exclude)
    numbers: dict[str, NumberColumn] = {"preamble": NumberColumn(rng, exclude)}
    texts = {scope: TextColumn(rng, exclude) for scope in ("preamble", "header")}
    for column, tokens in sorted(columns.items()):
        numbers[f"column {column}"] = NumberColumn(rng, exclude)
        numbers[f"column {column}"].prepare([t for t in tokens if kind(t) == "number"])
        texts[f"column {column}"] = TextColumn(rng, exclude)

    def replace(core: str, scope: str) -> str:
        category = kind(core)
        if category == "number":
            return numbers[scope].get(core)
        if category == "time":
            family, match = time_match(core)
            if family == "iso" and match.group("tz"):
                report.keep("UTC offset", match.group("tz"))
            return shifter.shift(core)
        if category == "text":
            return texts[scope].get(core)
        report.keep("unchanged cell", core)
        return core

    out: list[str] = []
    for row, record in enumerate(records):
        cells = []
        for column, cell in enumerate(record.cells):
            lead, core, trail = SPACED_RE.fullmatch(cell.value).groups()
            if not core:
                cells.append(cell.raw)
                continue
            if row == layout.header:
                if mask_headers:
                    new = texts["header"].get(core)
                else:
                    report.keep("header", core)
                    new = core
            elif row == layout.units:
                report.keep("units", core)
                new = core
            elif row < preamble_end:
                plan = preamble_plan[(row, column)]
                if plan is None:
                    new = replace(core, "preamble")
                else:
                    prefix, value = plan
                    report.keep("preamble key", prefix.rstrip(" :=\t") or prefix)
                    new = prefix + (replace(value.strip(SPACE), "preamble") if value else "")
            else:
                new = replace(core, f"column {column}")
            value = lead + new + trail
            cells.append('"' + value.replace('"', '""') + '"' if cell.quoted else value)
        out.append(delimiter.join(cells) + record.terminator)
    return Skeleton(bom + "".join(out).encode(codec), codec, report)
