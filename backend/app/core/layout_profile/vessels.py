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
    if re.fullmatch(r"[A-P](?:0?[1-9]|1[0-9]|2[0-4])", name, re.I):
        return name
    if re.search(r"(?:\d|\b)[ _-]*(?:valve|level|weight|pump)\b", name, re.I) or re.fullmatch(
        r"V\d+\s*[\[(]%[\])]", name, re.I
    ):
        return None
    matches = _VESSEL.findall(name)
    return matches[0] if len({title_key(m) for m in matches}) == 1 else None


def value_roles(draft: Proposal, *, all_options: bool = False) -> dict[int, dict[str, Any]]:
    choices = [
        o.sets for q in draft.questions if all_options or q.kind == "time_column" for o in q.options
    ]
    return {
        int(path[8:]): role
        for source in [draft.fields, *choices]
        for path, role in source.items()
        if path.startswith("columns.") and role.get("role") == "value"
    }


def vessel_choices(draft: Proposal, sheet: Sheet) -> Proposal:
    if (
        draft.fields.get("shape") != "wide"
        or sheet.sections
        or sheet.records
        or any(
            q.kind == "series" or any(o.sets.get("shape") == "long" for o in q.options)
            for q in draft.questions
        )
    ):
        return draft
    values = value_roles(draft)
    if len(values) < 2:
        return draft
    names = sheet.header
    groups: dict[str, list[int]] = {}
    spellings: dict[str, str] = {}
    conflict = set()
    for position, role in values.items():
        clock = role["time_column"]
        own = vessel_label(names[position])
        clock_name = vessel_label(names[clock])
        if own is not None and clock_name is not None and title_key(own) != title_key(clock_name):
            conflict.add(clock)
    for position, role in values.items():
        clock = role["time_column"]
        if clock in conflict:
            clock_name = vessel_label(names[clock])
            assert clock_name is not None
            label = spellings.setdefault(title_key(clock_name), clock_name)
            groups.setdefault(label, [])
        name = vessel_label(names[position]) or (
            vessel_label(names[clock]) if clock not in conflict else None
        )
        if name is not None:
            label = spellings.setdefault(title_key(name), name)
            groups.setdefault(label, []).append(position)
    if len(groups) > 1:
        return _offer(draft, sheet, values, groups)
    if sheet.groups is not None and all(sheet.groups[p] for p in values):
        groups = {}
        for p in values:
            name = sheet.groups[p]
            groups.setdefault(spellings.setdefault(title_key(name), name), []).append(p)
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
    blank = {
        p for p, h in enumerate(names) if not h and not any(t.strip() for _, t in sheet.cells(p))
    }
    ordered = sorted(clocks)
    separate = all(
        any(left < p < right for p in blank)
        for left, right in zip(ordered, ordered[1:], strict=False)
    )
    if separate or len({tuple(names[p] for p in positions) for positions in groups.values()}) == 1:
        return _offer(draft, sheet, values, groups)
    return draft


def _offer(
    draft: Proposal, sheet: Sheet, values: dict[int, dict[str, Any]], groups: dict[str, list[int]]
) -> Proposal:
    first = next(label for label, positions in groups.items() if positions)
    missing = tuple(sorted(set(values).difference(*groups.values())))
    sets: dict[str, Any] = {"series": {"select": first}}
    for label, positions in groups.items():
        for p in positions:
            sets[f"columns.{p}"] = {"series": label}
    options = [Option("vessels", f"Separate vessels · preview {first}", sets)]
    if len({sheet.header[p] for p in values}) == len(values):
        options.append(Option("one", "All measurements belong to one run", {"series": None}))
    evidence = tuple(
        Cell(sheet.header_index + 1, p, f"Column {p + 1} · {label} · {sheet.header[p]}")
        for label, positions in groups.items()
        for p in positions
    )
    question = Question("vessels", "series", tuple(values), tuple(options), evidence[:12])
    questions = [*draft.questions, question]
    if missing:
        choices = [
            Option(
                "unplaced",
                "Leave out",
                {f"columns.{p}": {"role": "unread", "reason": "other"} for p in missing},
            )
        ]
        for i, label in enumerate(groups):
            assign = {f"columns.{p}": {"series": label} for p in missing}
            choices.append(Option(f"place{i}", label, assign))
        questions.append(
            Question("placement", "series", missing, tuple(choices), (), per_column=True)
        )
    return replace(draft, questions=tuple(questions))
