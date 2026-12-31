"""Units stated in a profiled table and the elapsed units shared by proposal and execution."""

from __future__ import annotations

import re
from typing import Protocol

from app.core.layout_profile.cells import bare_unit, is_missing, trailing_unit
from app.core.layout_profile.columns import Elapsed, ElapsedUnit, TimeColumn
from app.core.layout_profile.grammar import TableLayout
from app.core.layout_profile.refusal import LAYOUT_UNIT_CONFLICT, LayoutRefusal, cell_refusal
from app.core.layout_profile.xlsx_sheet import reference

TIME_UNITS: dict[str, ElapsedUnit] = {
    **dict.fromkeys(
        ("s", "sec", "secs", "second", "seconds", "secondes", "sekunder", "sekunden"), "s"
    ),
    **dict.fromkeys(
        ("min", "mins", "minute", "minutes", "minutter", "minuten", "minuto", "minutos"), "min"
    ),
    **dict.fromkeys(
        (
            "h",
            "hr",
            "hrs",
            "hour",
            "hours",
            "heure",
            "heures",
            "horas",
            "hora",
            "timer",
            "stunden",
            "t",
        ),
        "h",
    ),
    **dict.fromkeys(
        ("d", "day", "days", "día", "días", "jour", "jours", "dag", "dage", "tag", "tage"), "d"
    ),
}
_BRACKETED = re.compile(r"[(\[]\s*([^\W\d_]+(?:\(s\)|\.)?)\s*[)\]]")
_WORD = re.compile(r"[^\W\d_]{2,}")
_SUFFIX = re.compile(r"[ _]([dh])$")
_BRACKETS = re.compile(r"\([^()]*\)|\[[^\[\]]*\]")
UNIT_LABELS: dict[ElapsedUnit, str] = {"s": "Seconds", "min": "Minutes", "h": "Hours", "d": "Days"}


class _TableHeader(Protocol):
    @property
    def header_index(self) -> int: ...

    @property
    def header_rows(self) -> int: ...

    @property
    def units(self) -> list[str] | None: ...

    def group_unit(self, position: int) -> str | None: ...

    def where(self, index: int, position: int) -> dict[str, str]: ...


def time_unit(text: str) -> ElapsedUnit | None:
    """Return the elapsed unit a unit cell such as ``h`` or ``[min]`` names, or None."""
    token = bare_unit(text)
    if token is None:
        return None
    name = token.casefold().removesuffix(".").removesuffix("(s)")
    return "h" if name in {"std", "stunde", "stunden"} else TIME_UNITS.get(name)


def marks_units_row(text: str) -> bool:
    """A bare Std can mean standard deviation until we know which column holds time."""
    return text.strip().casefold().removesuffix(".") != "std" and time_unit(text) is not None


def elapsed_unit_name(text: str) -> str | None:
    unit = time_unit(text)
    return UNIT_LABELS[unit].lower() if unit else None


def without_measured_unit(header: str) -> str:
    """Drop bracketed units such as ``(10^6 cell day/mL)``, whose words do not name a clock."""
    return _BRACKETS.sub(lambda part: part[0] if time_unit(part[0]) else " ", header)


def header_unit(header: str) -> ElapsedUnit | None:
    """Return the elapsed unit a header names, bracketed or as a word such as ``hours``."""
    if header.casefold() in {"día", "días"}:
        return "d"
    words = re.sub(
        r"\btime[\s_-]+of[\s_-]+day\b", "", without_measured_unit(header), flags=re.IGNORECASE
    )
    for token in _BRACKETED.findall(header):
        unit = time_unit(token)
        if unit is not None:
            return unit
    for match in _WORD.finditer(words):
        if re.search(r"(?:[/^·*]|\bper)\s*$", words[: match.start()], re.I) or re.match(
            r"\s*(?:[/^·*]|-?\d)", words[match.end() :]
        ):
            continue
        unit = TIME_UNITS.get(match[0].casefold())
        if unit is not None:
            return unit
    suffix = _SUFFIX.search(header.strip())
    return TIME_UNITS[suffix[1]] if suffix else None


def clock_name(header: str, scale: ElapsedUnit) -> str:
    """Remove a final scale from a clock label for comparison during revision review."""
    for part in _BRACKETED.finditer(header):
        if part.end() == len(header) and time_unit(part[1]) == scale:
            return header[: part.start()].rstrip()
    name, _, word = header.rpartition(" ")
    if word == scale or (len(word) > 1 and header_unit(header) == time_unit(word) == scale):
        return name.rstrip()
    return header


def wide_units(
    profile: TableLayout, table: _TableHeader, missing: frozenset[str]
) -> list[str | None]:
    if profile.units == "in_header":
        return [
            trailing_unit(name) or table.group_unit(position)
            for position, name in enumerate(profile.read_header())
        ]
    if profile.units == "row_below_header" and table.units is not None:
        return [None if is_missing(text, missing) else bare_unit(text) for text in table.units]
    return [None] * len(profile.columns)


def _conflict(
    declared: ElapsedUnit, text: str, row: int, position: int, name: str, **where: str
) -> LayoutRefusal:
    return cell_refusal(
        LAYOUT_UNIT_CONFLICT,
        f"conflicts with the profile's elapsed time unit {declared!r}",
        row_index=row,
        column=name,
        column_position=position,
        field="time_unit",
        text=text,
        declared_unit=declared,
        **where,
    )


def header_conflict(name: str, declared: ElapsedUnit, profile: TableLayout) -> str | None:
    """Return the conflicting scale, including an unreadable explicit header unit."""
    trailing = trailing_unit(name)
    if trailing is not None and profile.units == "in_header" and time_unit(trailing) != declared:
        return trailing
    unit = header_unit(name)
    return unit if unit != declared else None


def check_time_units(
    profile: TableLayout, table: _TableHeader, times: list[int], missing: frozenset[str]
) -> None:
    """Check the selected numeric clocks before any row can use the profile's scale."""
    names = profile.read_header()
    for position in times:
        column = profile.columns[position]
        assert isinstance(column, TimeColumn)
        if not isinstance(column.time, Elapsed):
            continue
        declared = column.time.unit
        name = names[position]
        unit = header_conflict(name, declared, profile)
        row = table.header_index + table.header_rows - 1
        if unit is not None:
            raise _conflict(declared, unit, row, position, name, **table.where(row, position))
        if table.units is not None:
            text = table.units[position].strip()
            if not is_missing(text, missing) and time_unit(text) != declared:
                raise _conflict(
                    declared, text, row + 1, position, name, **table.where(row + 1, position)
                )


def changed_time_header(
    profile: TableLayout,
    find: tuple[str, ...],
    cells: list[str],
    row: int,
    *,
    sheet: str | None = None,
    left: int = 0,
) -> LayoutRefusal | None:
    """Explain an otherwise matching header only if no exact header wins the search."""
    if len(cells) != len(find):
        return None
    changed: list[tuple[int, ElapsedUnit]] = []
    for position, actual in enumerate(cells):
        if actual != find[position]:
            column = profile.columns[position]
            if not isinstance(column, TimeColumn) or not isinstance(column.time, Elapsed):
                return None
            changed.append((position, column.time.unit))
    unread = profile.outside_selection().unread
    for position, declared in changed:
        unit = header_conflict(cells[position], declared, profile)
        if unit is not None and position not in unread:
            where = (
                {}
                if sheet is None
                else {"sheet": sheet, "cell": reference(sheet, row, left + position)}
            )
            return _conflict(declared, unit, row, position, cells[position], **where)
    return None
