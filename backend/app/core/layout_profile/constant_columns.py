"""Review choices for metadata and measurements that hold one value."""

import re
from collections.abc import Collection
from dataclasses import replace

from app.core.gas_references import is_setpoint_label
from app.core.layout_profile.cells import trailing_unit
from app.core.layout_profile.clock_questions import clocks_for
from app.core.layout_profile.column_names import UNIT_NAME, VALUE_NAME
from app.core.layout_profile.proposal import Cell, Option, Proposal, Question
from app.core.layout_profile.sniff import Sheet
from app.core.layout_profile.time_typing import Cells, is_number

_MEASUREMENT = re.compile(
    r"(?<![a-z])(?:ph|do|po2|pco2|od\s*\d*|rpm|temp(?:erature)?|pressure|agitation|"
    r"flow|volume|concentration|density|conductivity|turbidity|pv)(?![a-z])",
    re.I,
)


def constant(cells: Cells) -> bool:
    if len(cells) < 2:
        return False
    it = iter(cells)
    first = next(it)[1]
    return all(text == first for _, text in it)


def setpoint(header: str) -> bool:
    return (
        is_setpoint_label(header)
        or re.search(r"(?<![a-z])target(?![a-z])", header, re.I) is not None
    )


def ambiguous_number(sheet: Sheet, p: int, cells: Cells, decimal: str) -> bool:
    if not constant(cells) or not is_number(next(iter(cells))[1], decimal):
        return False
    header = sheet.header[p]
    if re.search(
        r"(?<![a-z])(?:dilution|factor|path[ _-]*length|multiplier)(?![a-z])", header, re.I
    ):
        return True
    return not (
        trailing_unit(header) is not None
        or (sheet.units is not None and sheet.units[p].strip())
        or (sheet.groups is not None and trailing_unit(sheet.groups[p]) is not None)
        or _MEASUREMENT.search(header) is not None
        or setpoint(header)
        or VALUE_NAME.fullmatch(header) is not None
    )


def constant_choices(
    draft: Proposal, sheet: Sheet, filled: list[Cells], quality: Collection[int], decimal: str
) -> Proposal:
    fields = dict(draft.fields)
    choices = list(draft.defaults)
    assigned = {path for q in draft.questions for option in q.options for path in option.sets}
    for p, name in enumerate(sheet.header):
        path = f"columns.{p}"
        role = fields.get(path, {})
        kind = role.get("role")
        if (
            path in assigned
            or p in quality
            or not name
            or kind not in {"unit", "value", "unread", "identifier"}
            or kind == "unread"
            and role["reason"] not in {"text", "flag", "comment"}
            or kind == "value"
            and fields["shape"] == "long"
            or not constant(filled[p])
        ):
            continue
        row, text = next(iter(filled[p]))
        if kind == "identifier" and fields["shape"] == "long":
            # One vessel applies to every tag, even when their timestamps differ.
            options = [
                Option("identifier", "Not imported · verify one vessel", {path: role}),
                Option("unread", "Not imported", {path: {"role": "unread", "reason": "constant"}}),
            ]
        else:
            if kind in {"identifier", "unread"}:
                if is_number(text, decimal):
                    continue
                kind = "unread"
                role = {"role": "unread", "reason": "constant"}
                if UNIT_NAME.fullmatch(re.split(r"[ _.-]+", name)[-1]):
                    role["unit_text"] = text
                fields[path] = role
            labels = {
                "value": "Measurement",
                "unread": "Not imported",
                "unit": "Unit of each reading",
            }
            options = [
                Option(kind, labels[kind], {path: role}),
                Option("identifier", "Identifier", {path: {"role": "identifier"}}),
            ]
        if kind in {"unit", "value"}:
            reason = "setpoint" if setpoint(name) else "other"
            options.append(
                Option(reason, "Not imported", {path: {"role": "unread", "reason": reason}})
            )
        evidence = (Cell(row + 1, p, text),)
        choices.append(Question(path, "identifier", (p,), tuple(options), evidence))
    return replace(draft, fields=fields, defaults=tuple(choices))


def identifier_question(
    constants: list[int],
    clocks: list[int],
    long: bool,
    filled: list[Cells],
    decimal: str,
) -> Question:
    named = {f"columns.{p}": {"role": "identifier"} for p in constants}
    options = [Option("identifier", "Identifier", named)]
    sets: dict[str, dict[str, dict[str, str | int]]] = {k: {} for k in ("value", "unread")}
    evidence = []
    for p in constants:
        path = f"columns.{p}"
        row, text = next(iter(filled[p]))
        evidence.append(Cell(row + 1, p, text))
        numeric = is_number(text, decimal)
        if not numeric or long:
            sets["unread"][path] = {"role": "unread", "reason": "other" if numeric else "text"}
        else:
            fitting = clocks_for(p, clocks)
            if len(fitting) == 1:
                sets["value"][path] = {"role": "value", "time_column": fitting[0]}
    options.extend(Option(key, key.title(), roles) for key, roles in sets.items() if roles)
    return Question(
        "", "identifier", tuple(constants), tuple(options), tuple(evidence), per_column=True
    )
