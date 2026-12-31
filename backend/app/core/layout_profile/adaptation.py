"""A reviewed layout set against a file of its layout that holds another set of columns."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.core.digests import UTF8_COMPACT, canonical_bytes
from app.core.layout_profile.cells import is_missing
from app.core.layout_profile.columns import Column, Elapsed, TimeColumn, Timestamp, ValueColumn
from app.core.layout_profile.grammar import LayoutProfile, parse_profile
from app.core.layout_profile.proposal import Proposal
from app.core.layout_profile.refusal import LayoutRefusal
from app.core.layout_profile.time_typing import time_role
from app.core.layout_profile.units import (
    UNIT_LABELS,
    clock_name,
    header_conflict,
    header_unit,
    time_unit,
)

Role = Mapping[str, Any]


@dataclass(frozen=True)
class Adaptation:
    """A reviewed layout set against a file's header.

    Attributes:
        known: The file's header cells the layout reads, in the file's order.
        new: The file's header cells the layout does not read, in the file's order.
        absent: The layout's header cells the file does not hold, in the layout's order.
        layout: The layout adapted to the file's columns, or None when a new column's role
            is left to a question, the file lacks the column ``unread_rows`` names, or the
            adapted layout is not grammar 1.
        time_unit_changes: Changes in elapsed scale for the reviewer to approve.
    """

    known: tuple[str, ...]
    new: tuple[str, ...]
    absent: tuple[str, ...]
    layout: LayoutProfile | None
    time_unit_changes: tuple[str, ...] = ()


def pair(reviewed: Sequence[str], header: Sequence[str]) -> dict[int, int]:
    """Return each header position with the reviewed position of the same text.

    A text that repeats pairs occurrence by occurrence, in order.
    """
    positions: dict[str, list[int]] = {}
    for position, text in enumerate(reviewed):
        positions.setdefault(text, []).append(position)
    seen: dict[str, int] = {}
    pairs: dict[int, int] = {}
    for position, text in enumerate(header):
        occurrence = seen[text] = seen.get(text, 0) + 1
        found = positions.get(text, [])
        if occurrence <= len(found):
            pairs[position] = found[occurrence - 1]
    return pairs


def settled_columns(proposal: Proposal) -> dict[int, Role]:
    """Return the role a draft gives each column no question leaves open."""
    asked = {
        path
        for question in proposal.questions
        for option in question.options
        for path in option.sets
    }
    return {
        int(path.partition(".")[2]): role
        for path, role in proposal.fields.items()
        if path.startswith("columns.") and path not in asked
    }


def _kept(column: Column, moved: Mapping[int, int]) -> Role | None:
    kept = column.model_dump(mode="json")
    if isinstance(column, ValueColumn):
        time = moved.get(column.time_column)
        if time is None:
            return None
        kept["time_column"] = time
    if isinstance(column, TimeColumn) and isinstance(column.time, Timestamp):
        clock = column.time.clock_column
        if clock is not None:
            if clock not in moved:
                return None
            kept["time"]["clock_column"] = moved[clock]
    return kept


def _adapt_clocks(
    layout: LayoutProfile,
    header: Sequence[str],
    moved: Mapping[int, int],
    units: Sequence[str] | None,
    columns: list[Role | None],
) -> tuple[str, ...]:
    changes = []
    unread = layout.outside_selection().unread
    missing = frozenset(marker.casefold() for marker in layout.number.missing)
    for reviewed, position in moved.items():
        column = layout.columns[reviewed]
        if not isinstance(column, TimeColumn) or not isinstance(column.time, Elapsed):
            continue
        if reviewed in unread:
            continue
        name = header[position]
        unit = header_unit(name) if name != layout.header.find[reviewed] else None
        if (
            layout.units == "row_below_header"
            and units is not None
            and not is_missing(units[position], missing)
        ):
            stated = time_unit(units[position])
            if unit is not None and stated != unit:
                continue
            unit = stated
        if unit is None or unit == column.time.unit:
            continue
        if header_conflict(name, unit, layout) is None:
            columns[position] = time_role(Elapsed(kind="elapsed", unit=unit))
            changes.append(
                f"Table column {position + 1} ({name}) uses "
                f"{UNIT_LABELS[unit].lower()}. The approved profile uses "
                f"{UNIT_LABELS[column.time.unit].lower()}."
            )
    return tuple(changes)


def _adapted(
    layout: LayoutProfile,
    header: Sequence[str],
    columns: list[Role | None],
    sheet: str | None,
    moved: Mapping[int, int],
) -> LayoutProfile | None:
    if any(column is None for column in columns):
        return None
    document = layout.model_dump(mode="json")
    if layout.unread_rows is not None:
        rule = document["unread_rows"]
        for entry in [rule, *rule.get("also", [])]:
            if entry["column"] not in moved:
                return None
            entry["column"] = moved[entry["column"]]
    document["header"]["find"] = list(header)
    document["columns"] = columns
    if sheet is not None and document["container"]["kind"] == "workbook":
        document["container"]["sheet"] = sheet
    try:
        return parse_profile(canonical_bytes(document, UTF8_COMPACT))
    except LayoutRefusal:
        return None


def only_clock_units_changed(layout: LayoutProfile, header: Sequence[str]) -> bool:
    """Require identical table structure and clock labels apart from explicit unit suffixes."""
    original = layout.header.find
    if len(header) != len(original):
        return False
    changed = False
    for index, name in enumerate(header):
        if name == original[index]:
            continue
        column = layout.columns[index]
        unit = header_unit(name)
        if (
            not isinstance(column, TimeColumn)
            or not isinstance(column.time, Elapsed)
            or unit is None
            or header_unit(original[index]) not in (None, column.time.unit)
            or clock_name(name, unit) != clock_name(original[index], column.time.unit)
        ):
            return False
        changed = True
    return changed


def adapt(
    layout: LayoutProfile,
    header: Sequence[str],
    drafted: Mapping[int, Role],
    sheet: str | None = None,
    units: Sequence[str] | None = None,
    same_clocks: bool = False,
) -> Adaptation:
    """Return a reviewed layout set against a file's header, and adapted to its columns.

    A column the layout reads keeps its role, its time column moved to where the file
    holds it; one whose time column the file lacks, and every new column, takes the role
    ``drafted`` gives it. A selected elapsed clock takes a new unit for review when the
    header or units row states it and the two agree. ``unread_rows`` names its column where
    the file holds it. Other fields keep the reviewed values except the header and sheet.
    """
    pairs = {i: i for i in range(len(header))} if same_clocks else pair(layout.header.find, header)
    moved = {reviewed: position for position, reviewed in pairs.items()}
    columns: list[Role | None] = []
    for position in range(len(header)):
        reviewed = pairs.get(position)
        kept = None if reviewed is None else _kept(layout.columns[reviewed], moved)
        columns.append(kept if kept is not None else drafted.get(position))
    changes = _adapt_clocks(layout, header, moved, units, columns)
    return Adaptation(
        known=tuple(header[position] for position in sorted(pairs)),
        new=tuple(text for position, text in enumerate(header) if position not in pairs),
        absent=tuple(
            text for position, text in enumerate(layout.header.find) if position not in moved
        ),
        layout=_adapted(layout, header, columns, sheet, moved),
        time_unit_changes=changes,
    )


def kept_rules[Rule](
    layout: LayoutProfile, rules: Mapping[str, Rule], known: Sequence[str]
) -> dict[str, Rule]:
    """Return the channel rules a file's known headers keep: every rule of a long table's tags."""
    if layout.shape == "long":
        return dict(rules)
    names = set(known)
    return {name: rule for name, rule in rules.items() if name in names}
