"""Offer vessel assignments when the same measurements appear in separate column groups."""

import re
from dataclasses import replace
from typing import Any

from app.core.layout_profile.proposal import Cell, Option, Proposal, Question
from app.core.layout_profile.sections import title_key
from app.core.layout_profile.sniff import Sheet

_VESSEL = re.compile(
    r"(?<![A-Za-z0-9])(?:[VR]\d+|(?:vessel|reactor|fermenter|well|tank|flask|batch)"
    r"[ _#-]*(?:[A-Za-z]\d*|\d+))(?![A-Za-z0-9])",
    re.IGNORECASE,
)


def vessel_label(name: str) -> str | None:
    matches = _VESSEL.findall(name)
    return matches[0] if len({title_key(m) for m in matches}) == 1 else None


def vessel_choices(draft: Proposal, sheet: Sheet) -> Proposal:
    if (
        draft.fields.get("shape") != "wide"
        or sheet.sections
        or sheet.records
        or any(q.kind in {"series", "shape", "time_column", "unread_rows"} for q in draft.questions)
    ):
        return draft
    values = {
        int(path[8:]): role
        for path, role in draft.fields.items()
        if path.startswith("columns.") and role["role"] == "value"
    }
    if len(values) < 2:
        return draft
    names = sheet.header
    groups: dict[str, list[int]] = {}
    spellings: dict[str, str] = {}
    for position, role in values.items():
        name = vessel_label(names[position]) or vessel_label(names[role["time_column"]])
        if name is None:
            break
        label = spellings.setdefault(title_key(name), name)
        groups.setdefault(label, []).append(position)
    else:
        if len(groups) > 1:
            return _offer(draft, sheet, values, groups)
    if sheet.groups is not None and all(sheet.groups[p] for p in values):
        groups = {}
        for p in values:
            groups.setdefault(sheet.groups[p], []).append(p)
        titles = {
            tuple(names[p].removeprefix(f"{name} / ") for p in positions)
            for name, positions in groups.items()
        }
        if len(groups) > 1 and len(titles) == 1:
            return _offer(draft, sheet, values, groups)
    clocks = {v["time_column"] for v in values.values()}
    if len(clocks) < 2:
        return draft
    groups = {}
    for position, role in values.items():
        groups.setdefault(f"Column {role['time_column'] + 1}", []).append(position)
    if len({tuple(names[p] for p in positions) for positions in groups.values()}) == 1:
        return _offer(draft, sheet, values, groups)
    return draft


def _offer(
    draft: Proposal, sheet: Sheet, values: dict[int, dict[str, Any]], groups: dict[str, list[int]]
) -> Proposal:
    first = next(iter(groups))
    sets: dict[str, Any] = {"series": {"select": first}}
    for label, positions in groups.items():
        for p in positions:
            sets[f"columns.{p}"] = {**values[p], "series": label}
    options = [Option("vessels", f"Separate vessels · preview {first}", sets)]
    if len({sheet.header[p] for p in values}) == len(values):
        options.append(Option("one", "All measurements belong to one run", {"series": None}))
    evidence = tuple(
        Cell(sheet.header_index + 1, p, f"Column {p + 1} · {label} · {sheet.header[p]}")
        for label, positions in groups.items()
        for p in positions
    )
    question = Question("vessels", "series", tuple(values), tuple(options), evidence[:12])
    return replace(draft, questions=(*draft.questions, question))
