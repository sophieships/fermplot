"""A date field beside an explicitly UTC clock, including ambiguous day/month order."""

import re
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import date
from typing import TYPE_CHECKING

from app.core.layout_profile.proposal import Cell, Option, Proposal, Question
from app.core.layout_profile.refusal import LAYOUT_NOT_TABULAR, LayoutRefusal
from app.core.layout_profile.workbook_cells import Cell as Stored
from app.core.layout_profile.workbook_cells import cell_text

if TYPE_CHECKING:
    from app.core.layout_profile.sniff import Sheet

_CLOCK = re.compile(r"(?:heure|time)\s*\(?UTC\)?", re.I)
Pair = tuple[int, int, bool]


def _date(value: str, day_first: bool) -> str:
    a, b, y = map(int, value.strip().split("/"))
    return (date(y, b, a) if day_first else date(y, a, b)).isoformat()


def dated[T: Stored](cells: Sequence[T], pair: Pair) -> list[T | str]:
    day, clock, day_first = pair
    result: list[T | str] = []
    result.extend(cells)
    try:
        stamp = _date(cell_text(cells[day]), day_first)
    except ValueError as exc:
        raise LayoutRefusal(
            LAYOUT_NOT_TABULAR, "Check the date beside the UTC clock.", {"reason": "utc_date"}
        ) from exc
    result[clock] = f"{stamp}T{cell_text(cells[clock]).strip()}Z"
    return result


def paired_clock(sheet: "Sheet", propose: Callable[["Sheet"], Proposal]) -> Proposal | None:
    if sheet.calendar is not None:
        return None
    dates = [p for p, h in enumerate(sheet.header) if h.casefold() == "date"]
    clocks = [p for p, h in enumerate(sheet.header) if _CLOCK.fullmatch(h)]
    if len(dates) != 1 or len(clocks) != 1 or not sheet.rows:
        return None
    day, clock = dates[0], clocks[0]
    if not all(
        re.fullmatch(r"\d{1,2}/\d{1,2}/\d{4}", r[day].strip())
        and re.fullmatch(r"\d\d:\d\d:\d\d", r[clock].strip())
        for _, r in sheet.rows
    ):
        return None
    choices = []
    for order, first in (("day", True), ("month", False)):
        try:
            for _, value in sheet.cells(day):
                _date(value, first)
        except ValueError:
            continue
        choices.append(
            Option(
                f"{order}_first",
                f"{order.title()} first · UTC",
                {"header.utc_pair": [day, clock, first]},
            )
        )
    if not choices:
        raise LayoutRefusal(
            LAYOUT_NOT_TABULAR, "Use one date order beside the UTC clock.", {"reason": "utc_date"}
        )
    rows = tuple((i, dated(r, (day, clock, choices[0].id == "day_first"))) for i, r in sheet.rows)
    draft = propose(replace(sheet, rows=rows, calendar=day))
    if len(choices) == 1:
        return replace(draft, fields={**draft.fields, **choices[0].sets})
    evidence = tuple(Cell(i + 1, day, r[day]) for i, r in sheet.rows[:3])
    question = Question("utc", "date_order", (day, clock), tuple(choices), evidence)
    return replace(draft, questions=(question, *draft.questions))
