"""Compound vessel identifiers and repeat runs with a fresh elapsed clock."""

from collections import Counter
from collections.abc import Iterable, Sequence

from app.core.layout_profile.columns import Column, SeriesKeyColumn
from app.core.layout_profile.proposal import Cell, Option, Question
from app.core.layout_profile.refusal import LAYOUT_NOT_TABULAR, LayoutRefusal
from app.core.layout_profile.workbook_cells import Cell as Stored
from app.core.layout_profile.workbook_cells import cell_text


class Keys:
    def __init__(self, key: SeriesKeyColumn) -> None:
        self.parts = key.parts
        self.restarts = frozenset(key.restarts)
        self.counts: Counter[str] = Counter()

    def read(self, index: int, cells: Sequence[Stored], first: str) -> str:
        values = [first, *(cell_text(cells[p]).strip() for p in self.parts)]
        if any(not value or " · " in value for value in values):
            raise LayoutRefusal(
                LAYOUT_NOT_TABULAR,
                f"Check the vessel labels on row {index + 1}.",
                {"reason": "series_key"},
            )
        name = " · ".join(values)
        if self.restarts:
            if index in self.restarts:
                self.counts[name] += 1
            return f"{name} · run {self.counts[name] + 1}"
        return name


def joint_key(columns: Sequence[Column]) -> Keys | None:
    return next(
        (Keys(c) for c in columns if isinstance(c, SeriesKeyColumn) and (c.parts or c.restarts)),
        None,
    )


def combined(
    rows: Iterable[tuple[int, list[str]]],
    header: Sequence[str],
    positions: list[int],
    restarts: list[int],
) -> Question:
    first, *parts = positions
    key = SeriesKeyColumn(role="series_key", parts=tuple(parts), restarts=tuple(restarts))
    keys = Keys(key)
    labels = dict.fromkeys(keys.read(i, r, r[first].strip()) for i, r in rows)
    name = " + ".join(header[p] for p in positions)
    sets = {f"columns.{p}": {"role": "unread", "reason": "text"} for p in parts}
    sets[f"columns.{first}"] = key.model_dump(mode="json")
    options = tuple(
        Option(f"group{i}", f"{name} = {label}", {**sets, "series": {"select": label}})
        for i, label in enumerate(labels)
    )
    evidence = tuple(Cell(i + 1, first, f"Row {i + 1} · new run") for i in restarts[:5])
    return Question("", "series", tuple(positions), options, evidence)
