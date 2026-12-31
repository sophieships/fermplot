"""Review time and scale in a table whose first row already holds measurements."""

from typing import Any

from app.core.layout_profile.columns import Elapsed, Timestamp
from app.core.layout_profile.proposal import Cell, Option, Proposal, Question, numbered
from app.core.layout_profile.refusal import LAYOUT_NOT_TABULAR, LayoutRefusal
from app.core.layout_profile.time_typing import Cells, is_number, time_role, type_time
from app.core.layout_profile.units import UNIT_LABELS


def unnamed_proposal(
    fields: dict[str, Any],
    questions: list[Question],
    columns: list[Cells],
    decimal: str,
    defaults: list[Question],
) -> Proposal:
    fields.update({"header.unnamed": True, "shape": "wide", "units": "none"})
    options = []
    numeric = [all(is_number(text, decimal) for _, text in cells) for cells in columns]
    for p, cells in enumerate(columns):
        if any(not number for i, number in enumerate(numeric) if i != p):
            continue
        clock = f"columns.{p}"
        typing = type_time(p, "Time", cells, decimal, None)
        if typing is None:
            continue
        if isinstance(typing.time, Timestamp):
            roles = {clock: time_role(typing.time)}
            options.append(Option(f"{p}:timestamp", f"Column {p + 1} · Timestamp", roles))
        elif numeric[p]:
            for unit, name in UNIT_LABELS.items():
                sets = {clock: time_role(Elapsed(kind="elapsed", unit=unit))}
                options.append(Option(f"{p}:{unit}", f"Column {p + 1} · {name}", sets))
    if not options:
        raise LayoutRefusal(
            LAYOUT_NOT_TABULAR,
            "Add a header and a time unit to this table.",
            {"reason": "no_header"},
        )
    evidence = tuple(
        Cell(i + 1, p, text) for p, cells in enumerate(columns[:5]) for i, text in list(cells)[:1]
    )
    ask = Question("clock", "time_column", (), tuple(options), evidence)
    return Proposal(fields, numbered([ask, *questions]), {}, tuple(defaults))
