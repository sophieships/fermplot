"""Repeated one-row headers, optionally preceded by a vessel or sample name."""

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from app.core.layout_profile.blocks import MARKER_CHARS, MAX_BLOCKS
from app.core.layout_profile.grammar import TableLayout
from app.core.layout_profile.numbers import number_formats
from app.core.layout_profile.proposal import Cell, Option, Question
from app.core.layout_profile.refusal import (
    LAYOUT_BLOCK_ABSENT,
    LAYOUT_BLOCK_REPEATED,
    LAYOUT_BLOCK_UNDECLARED,
    LAYOUT_NOT_TABULAR,
    LayoutRefusal,
    echo,
    repeated_header,
)
from app.core.layout_profile.units import without_measured_unit
from app.core.numeric_cells import CellReading, read_cell

TIMEISH = re.compile(
    r"\d{1,4}[-./]\d{1,2}[-./]\d{1,4}(?:[ T]+\d{1,2}:\d{2}\S*(?: ?[AaPp][Mm])?)?"
    r"|\d+:\d{2}(?::\d{2})?(?:\.\d+)?",
    re.ASCII,
)


def looks_valued(text: str) -> bool:
    """Return whether a cell reads as a number under either decimal, or looks like a time."""
    token = text.strip()
    return TIMEISH.fullmatch(token) is not None or any(number_formats(token))


# "Day 3" is one time point and "g/L/hour" is a rate, so neither names a clock.
TIME_NAME = re.compile(
    r"(?<![a-z])(?:time|elapsed|duration|age|timepoint|tiempo|kulturzeit|"
    r"fermentationszeit|temps|durée|zeit|prozesszeit|laufzeit|"
    r"versuchszeit|dauer|tid|procestid|forløbet)(?![a-z])|"
    r"(?<![a-z/^·*])(?<!per )(?:hours?|days?|días?|jours?|tage?|dage?|stunden?)"
    r"(?![a-z]| *[/^·*]| *-?\d)",
    re.IGNORECASE,
)
STAMP_NAME = re.compile(
    r"(?<![a-z])(?:timestamp|datetime|stamp|date|datum|dato|fecha|clock|uhrzeit|date/time)(?![a-z])",
    re.IGNORECASE,
)


def title_key(label: str) -> str:
    return re.sub(r"[\s_#-]", "", label).casefold()


def names_clock(header: str) -> bool:
    name = without_measured_unit(header)
    return bool(TIME_NAME.search(name) or STAMP_NAME.search(name))


def named_header(cells: Sequence[str]) -> bool:
    return sum(bool(c.strip()) for c in cells) >= 2 and any(names_clock(c) for c in cells)


@dataclass(frozen=True)
class Section:
    header: int
    end: int
    title: str | None
    count: int
    metadata: int | None = None

    @property
    def label(self) -> str:
        return self.title or f"Row {self.header + 1}"


def _metadata(headers: Sequence[int], cells: Callable[[int], Sequence[str]]) -> dict[int, int]:
    starts = {}
    reference: tuple[str, ...] | None = None
    for header in headers:
        if header < 3 or any(cells(header - 1)):
            return {}
        names = []
        index = header - 2
        while index >= 0 and any(row := cells(index)):
            if not row[0] or any(row[2:]) or read_cell(row[0])[0] is CellReading.FINITE:
                return {}
            names.append(row[0])
            index -= 1
        if len(names) < 2 or (reference is not None and tuple(names) != reference):
            return {}
        starts[header] = index + 1
        reference = tuple(names)
    return starts


def sections(
    headers: Sequence[int], height: int, cells: Callable[[int], Sequence[str]], units: bool
) -> tuple[Section, ...]:
    if len(headers) < 2:
        return ()
    if len(headers) > MAX_BLOCKS:
        raise repeated_header(headers)
    metadata = _metadata(headers, cells)
    earlier = None
    positions: list[int] = []
    for row in range(metadata.get(headers[0], headers[0])):
        above = cells(row)
        if named_header(above):
            earlier = row
            positions = [p for p, c in enumerate(above) if names_clock(c)]
        elif earlier is not None and any(
            p < len(above) and looks_valued(above[p]) for p in positions
        ):
            raise LayoutRefusal(
                LAYOUT_NOT_TABULAR,
                f"Row {earlier + 1} has different columns. Split the tables or align headers.",
                {"reason": "different_headers", "rows": [earlier + 1, headers[0] + 1]},
            )
    titles: dict[int, str] = {}
    for row in headers:
        if not row:
            continue
        above = cells(row - 1)
        if not above or not above[0] or any(above[1:]):
            continue
        if read_cell(above[0])[0] is not CellReading.FINITE:
            titles[row] = above[0]
    found = []
    seen: set[str] = set()
    for i, row in enumerate(headers):
        end = height
        if i + 1 < len(headers):
            following = headers[i + 1]
            end = metadata.get(following, following - int(following in titles))
        count = sum(any(cells(n)) for n in range(row + 1 + units, end))
        part = Section(row, end, titles.get(row), count, metadata.get(row))
        if not count or len(part.label) > MARKER_CHARS:
            raise repeated_header(headers)
        key = title_key(part.label)
        if key in seen:
            raise LayoutRefusal(
                LAYOUT_BLOCK_REPEATED,
                f"Row {row} repeats the title {echo(part.label)!r}. Use distinct titles.",
                {
                    "marker": echo(part.label),
                    "rows": [r for r, t in titles.items() if title_key(t) == key],
                    "row": row,
                },
            )
        seen.add(key)
        found.append(part)
    return tuple(found)


def section_question(parts: tuple[Section, ...], units: bool) -> Question:
    markers = [part.label for part in parts]
    sets = {
        "blocks": {"source": "headers", "read": [{"marker": label} for label in markers]},
        "series": {"select": markers[0]},
    }
    options = [Option("separate", f"Separate tables · preview {markers[0]}", sets)]
    if not units and all(part.title is None and part.metadata is None for part in parts):
        options.append(Option("join", "One run with repeated headers", {"header.repeat": True}))
    evidence = tuple(
        Cell(
            part.header + 1,
            0,
            f"{part.label} · rows {part.header + 1}–{part.end}"
            + (
                f" · metadata {part.metadata + 1}–{part.header - 1} left out"
                if part.metadata is not None
                else ""
            ),
        )
        for part in parts[:10]
    )
    return Question("", "series", (), tuple(options), evidence)


@dataclass(frozen=True)
class SectionRead:
    start: int
    end: int
    series: tuple[tuple[str, int, int], ...]
    repeated: frozenset[int]

    def accounting(self, height: int, header: Sequence[str]) -> dict[str, object]:
        if self.repeated:
            numbers = sorted(row + 1 for row in self.repeated)
            return {
                "unread_row_numbers": numbers,
                "rows_unread": len(numbers),
                "unread_sample": [
                    {"row": row, "cells": [echo(cell) for cell in header]} for row in numbers[:5]
                ],
            }
        return {"rows_outside_block": height - (self.end - self.start), "preamble_rows": 0}


def read_sections(
    profile: TableLayout,
    headers: Sequence[int],
    height: int,
    cells: Callable[[int], Sequence[str]],
) -> SectionRead:
    parts = sections(headers, height, cells, profile.units == "row_below_header")
    if profile.header.repeat:
        if not parts or any(part.title is not None for part in parts):
            raise LayoutRefusal(
                LAYOUT_BLOCK_ABSENT,
                "Check the repeated headers and table titles.",
                {"marker": "repeated header"},
            )
        return SectionRead(headers[0], height, (), frozenset(headers[1:]))
    assert profile.blocks is not None
    expected = profile.blocks.markers()
    for part in parts:
        if part.label not in expected:
            raise LayoutRefusal(
                LAYOUT_BLOCK_UNDECLARED,
                f"Check the title above row {part.header + 1}.",
                {"row": part.header + 1, "value": echo(part.label)},
            )
    missing = sorted(expected - {part.label for part in parts})
    if missing:
        raise LayoutRefusal(
            LAYOUT_BLOCK_ABSENT,
            f"Missing table {echo(missing[0])!r}. Check the headers.",
            {"marker": echo(missing[0])},
        )
    block = profile.read_block()
    assert block is not None
    chosen = next(part for part in parts if part.label == block.label)
    series = tuple((part.label, part.header, part.count) for part in parts)
    return SectionRead(chosen.header, chosen.end, series, frozenset())
