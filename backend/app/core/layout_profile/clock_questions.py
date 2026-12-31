"""Group compatible time choices so the user can answer once per clock."""

import re

from app.core.gas_references import is_setpoint_label
from app.core.layout_profile.column_names import INSTRUMENT
from app.core.layout_profile.proposal import Cell, Option, Question
from app.core.layout_profile.refusal import LAYOUT_NOT_TABULAR, LayoutRefusal
from app.core.layout_profile.sniff import Sheet
from app.core.layout_profile.time_typing import Cells, TimeTyping, is_number, time_role, type_time
from app.core.layout_profile.units import header_unit, time_unit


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


def process_time(
    sheet: Sheet,
    filled: list[Cells],
    decimal: str,
    typings: dict[int, TimeTyping],
    questions: list[Question],
) -> None:
    if typings:
        return
    instruments = [p for p, name in enumerate(sheet.header) if INSTRUMENT.search(name)]
    if not instruments:
        return
    possible = [p for p in instruments if re.search("acquisition|duration", sheet.header[p], re.I)]
    if len(possible) == 1:
        p = possible[0]
        name = sheet.header[p]
        typed = type_time(
            p,
            INSTRUMENT.sub("Time", name),
            filled[p],
            decimal,
            sheet.units[p] if sheet.units is not None else None,
        )
        if typed and typed.clock:
            typings[p] = typed
            if typed.time:
                options = (
                    Option(
                        "process",
                        f"Use {name} as process time",
                        {f"columns.{p}": time_role(typed.time)},
                    ),
                )
                questions.append(Question("", "time_column", (p,), options, typed.evidence))
            return
    raise LayoutRefusal(
        LAYOUT_NOT_TABULAR,
        "Which column gives sample time? Add sample times and their unit.",
        {"reason": "sample_time"},
    )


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
    filled: list[Cells],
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
        row, text = next(iter(filled[p]))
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
