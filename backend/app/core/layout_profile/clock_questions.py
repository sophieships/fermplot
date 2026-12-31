"""Group compatible time choices so the user can answer once per clock."""

import re

from app.core.layout_profile.cells import CellRejected, moment, read_time
from app.core.layout_profile.column_names import INSTRUMENT
from app.core.layout_profile.columns import Timestamp
from app.core.layout_profile.proposal import Option, Question
from app.core.layout_profile.refusal import LAYOUT_NOT_TABULAR, LayoutRefusal
from app.core.layout_profile.sections import names_clock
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


def preferred_clock(
    sheet: Sheet, filled: list[Cells], typings: dict[int, TimeTyping], decimal: str
) -> int | None:
    """Prefer a complete named clock when the other is sparse or gives the same times."""
    if len(typings) != 2:
        return None
    left, right = sorted(typings)
    if right != left + 1:
        return None
    count = len(sheet.packed.indices) if sheet.packed else len(sheet.rows)
    candidates = [p for p in typings if names_clock(sheet.header[p]) and len(filled[p]) == count]
    if not candidates:
        return None
    primary = candidates[0]
    other = right if primary == left else left
    clock = typings[primary].time
    alternate = typings[other].time
    if clock is None or alternate is None or count < 2:
        return None
    equivalent = clock.kind == alternate.kind
    previous = None
    spare = iter(filled[other])
    point = next(spare, None)
    for index, text in filled[primary]:
        try:
            current = moment(
                read_time(
                    clock,
                    text,
                    decimal=decimal,
                    zone="UTC",
                    row_number=index + 1,
                    column_name=sheet.header[primary],
                )
            )
            if previous is not None and current <= previous:
                return None
            previous = current
            if point and point[0] == index:
                if isinstance(clock, Timestamp) and text != point[1]:
                    # A naive timestamp and an offset time can coincide only in the test zone.
                    equivalent = False
                equivalent &= current == moment(
                    read_time(
                        alternate,
                        point[1],
                        decimal=decimal,
                        zone="UTC",
                        row_number=index + 1,
                        column_name=sheet.header[other],
                    )
                )
                point = next(spare, None)
        except CellRejected:
            return None
    if equivalent or (len(filled[other]) < count and not names_clock(sheet.header[other])):
        return primary
    return None
