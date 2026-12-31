"""Group compatible time choices so the user can answer once per clock."""

import re
from collections.abc import Iterator

from app.core.gas_references import is_setpoint_label
from app.core.layout_profile.proposal import Cell, Option, Question, QuestionKind
from app.core.layout_profile.sniff import Sheet
from app.core.layout_profile.time_typing import TimeTyping, is_number
from app.core.layout_profile.units import header_unit, time_unit

_TIME_KINDS: tuple[QuestionKind, ...] = ("time_encoding", "date_order", "elapsed_unit")


def time_questions(typings: dict[int, TimeTyping]) -> Iterator[Question]:
    for kind in _TIME_KINDS:
        group = {p: typing for p, typing in typings.items() if typing.ask == kind}
        if not group:
            continue
        choices = [(p, choice) for p, typing in group.items() for choice in typing.choices]
        options = []
        for option_id in dict.fromkeys(choice.id for _, choice in choices):
            if (
                option_id == "unread"
                and len(typings) == 1
                and any(c.id == "elapsed_hms" and c.column is not None for _, c in choices)
            ):
                continue
            same = [(p, choice) for p, choice in choices if choice.id == option_id]
            sets = {f"columns.{p}": c.column for p, c in same if c.column is not None}
            counts = [c.explains for _, c in same if c.explains is not None]
            explains = sum(counts) if counts else None
            options.append(Option(option_id, same[0][1].label, sets, explains))
        evidence = tuple(cell for typing in group.values() for cell in typing.evidence)
        yield Question("", kind, tuple(group), tuple(options), evidence, per_column=True)


def resolve_temps(
    typings: dict[int, TimeTyping], numbers: list[int], sheet: Sheet, decimal: str
) -> None:
    if len(typings) > 1:
        for p in list(typings):
            if (
                re.match(r"^temps\b", sheet.header[p], re.I)
                and header_unit(sheet.header[p]) is None
                and (sheet.units is None or time_unit(sheet.units[p]) is None)
                and all(is_number(t, decimal) for _, t in sheet.cells(p) if t)
            ):
                del typings[p]
                numbers.append(p)


def clocks_for(position: int, clocks: list[int]) -> list[int]:
    left = [clock for clock in clocks if clock < position]
    if not left:
        return clocks
    run = [left[-1]]
    while run[-1] - 1 in clocks:
        run.append(run[-1] - 1)
    return sorted(run)


def identifier_question(
    constants: list[int],
    clocks: list[int],
    long: bool,
    filled: list[list[tuple[int, str]]],
    decimal: str,
    header: tuple[str, ...],
) -> Question:
    named = {f"columns.{p}": {"role": "identifier"} for p in constants}
    options = [Option("identifier", "Identifier", named)]
    sets: dict[str, dict[str, dict[str, str | int]]] = {
        k: {} for k in ("value", "setpoint", "unread")
    }
    evidence = []
    for p in constants:
        path = f"columns.{p}"
        row, text = filled[p][0]
        evidence.append(Cell(row + 1, p, text))
        numeric = is_number(text, decimal)
        if not numeric or long:
            sets["unread"][path] = {"role": "unread", "reason": "other" if numeric else "text"}
        else:
            fitting = clocks_for(p, clocks)
            if len(fitting) == 1:
                sets["value"][path] = {"role": "value", "time_column": fitting[0]}
            if is_setpoint_label(header[p]) or re.search(
                r"(?<![a-z])target(?![a-z])", header[p], re.I
            ):
                sets["setpoint"][path] = {"role": "unread", "reason": "setpoint"}
    options.extend(Option(key, key.title(), roles) for key, roles in sets.items() if roles)
    return Question(
        "", "identifier", tuple(constants), tuple(options), tuple(evidence), per_column=True
    )
