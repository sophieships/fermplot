"""Matching the text of a workbook header across a row or down a column."""

import re
from dataclasses import dataclass
from typing import Literal

HeaderRows = Literal[1, 2]

_UNLIKELY_WORDS = frozenset(
    {
        "readme",
        "note",
        "notes",
        "description",
        "descriptions",
        "calibration",
        "calibrations",
        "setting",
        "settings",
        "info",
        "information",
        "about",
        "instructions",
        "legend",
    }
)
_WORD = re.compile(r"[a-z]+")


def unlikely_name(name: str) -> bool:
    words = _WORD.findall(name.casefold())
    pairs = {f"{a}{b}" for a, b in zip(words, words[1:], strict=False)}
    return bool(_UNLIKELY_WORDS & ({*words} | pairs))


GROUP_SEPARATOR = " / "


def combine(group: str, name: str) -> str:
    """Return the header text of a group label over a name: both joined, or the one present."""
    return f"{group}{GROUP_SEPARATOR}{name}" if group and name else group or name


def fallbacks(find: tuple[str, ...]) -> list[int]:
    table, matched = [0] * len(find), 0
    for index in range(1, len(find)):
        while matched and find[index] != find[matched]:
            matched = table[matched - 1]
        matched += find[index] == find[matched]
        table[index] = matched
    return table


def span(cells: list[str], find: tuple[str, ...], fallbacks: list[int]) -> int | None:
    """Return where ``find`` first starts in ``cells``.

    One Knuth-Morris-Pratt pass, so a long header with a repeated prefix costs a row's
    length, not its length times the header's.
    """
    matched = 0
    for index, cell in enumerate(cells):
        while matched and cell != find[matched]:
            matched = fallbacks[matched - 1]
        matched += cell == find[matched]
        if matched == len(find):
            return index - matched + 1
    return None


@dataclass(frozen=True)
class Candidate:
    """A table a sheet may hold: a header within its first rows over rows of readings.

    Attributes:
        header_row: The zero-based row the header starts at.
        header_rows: How many rows the header takes: names, or group labels over names.
        units: Whether a units row stands below the header.
        left: The zero-based first column.
        right: The zero-based last column.
        last_row: The zero-based last row of readings.
        timed: Whether a column reads as times.
        header: The header cells across the columns, a two-row header's joined.
        groups: Expanded group labels for a two-row header.
        unit_cells: The units row's cells, when there is one.
    """

    header_row: int
    header_rows: HeaderRows
    units: bool
    left: int
    right: int
    last_row: int
    timed: bool
    header: tuple[str, ...]
    unit_cells: tuple[str, ...] | None
    groups: tuple[str, ...] | None
    across: bool = False
    unnamed: bool = False
    readings: int = 0
    review_quality: bool = False
    title: str | None = None

    @property
    def data_start(self) -> int:
        """Return the zero-based row below the header and its units row."""
        return self.header_row + self.header_rows + self.units
