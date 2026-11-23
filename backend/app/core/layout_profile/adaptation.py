"""A reviewed layout set against a file of its layout that holds another set of columns."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.core.digests import UTF8_COMPACT, canonical_bytes
from app.core.layout_profile.columns import Column, ValueColumn
from app.core.layout_profile.grammar import LayoutProfile, parse_profile
from app.core.layout_profile.proposal import Proposal
from app.core.layout_profile.refusal import LayoutRefusal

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
    """

    known: tuple[str, ...]
    new: tuple[str, ...]
    absent: tuple[str, ...]
    layout: LayoutProfile | None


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
    return kept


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
        unread = moved.get(layout.unread_rows.column)
        if unread is None:
            return None
        document["unread_rows"]["column"] = unread
    document["header"] = {"find": list(header)}
    document["columns"] = columns
    if sheet is not None and document["container"]["kind"] == "workbook":
        document["container"]["sheet"] = sheet
    try:
        return parse_profile(canonical_bytes(document, UTF8_COMPACT))
    except LayoutRefusal:
        return None


def adapt(
    layout: LayoutProfile,
    header: Sequence[str],
    drafted: Mapping[int, Role],
    sheet: str | None = None,
) -> Adaptation:
    """Return a reviewed layout set against a file's header, and adapted to its columns.

    A column the layout reads keeps its role, its time column moved to where the file
    holds it; one whose time column the file lacks, and every new column, takes the role
    ``drafted`` gives it. ``unread_rows`` names its column where the file holds it. Every
    other field is the layout's, with the file's header, and a workbook's ``sheet`` when one
    is given.
    """
    pairs = pair(layout.header.find, header)
    moved = {reviewed: position for position, reviewed in pairs.items()}
    columns: list[Role | None] = []
    for position in range(len(header)):
        reviewed = pairs.get(position)
        kept = None if reviewed is None else _kept(layout.columns[reviewed], moved)
        columns.append(kept if kept is not None else drafted.get(position))
    return Adaptation(
        known=tuple(header[position] for position in sorted(pairs)),
        new=tuple(text for position, text in enumerate(header) if position not in pairs),
        absent=tuple(
            text for position, text in enumerate(layout.header.find) if position not in moved
        ),
        layout=_adapted(layout, header, columns, sheet, moved),
    )


def kept_rules[Rule](
    layout: LayoutProfile, rules: Mapping[str, Rule], known: Sequence[str]
) -> dict[str, Rule]:
    """Return the channel rules a file's known headers keep: every rule of a long table's tags."""
    if layout.shape == "long":
        return dict(rules)
    names = set(known)
    return {name: rule for name, rule in rules.items() if name in names}
