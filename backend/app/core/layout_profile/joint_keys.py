"""Compound vessel identifiers and repeat runs with a fresh elapsed clock."""

from collections import Counter
from collections.abc import Callable, Iterable, Sequence

from app.core.layout_profile.cells import is_missing
from app.core.layout_profile.columns import Column, SeriesKeyColumn
from app.core.layout_profile.grammar import LayoutProfile
from app.core.layout_profile.proposal import Cell, Option, Question
from app.core.layout_profile.refusal import (
    LAYOUT_IDENTIFIER_CHANGED,
    LAYOUT_SERIES_KEY_MISSING,
    LAYOUT_SEVERAL_SERIES,
    LayoutRefusal,
    echo,
)
from app.core.layout_profile.workbook_cells import Cell as Stored
from app.core.layout_profile.workbook_cells import cell_text


class Keys:
    def __init__(self, key: SeriesKeyColumn) -> None:
        self.parts = key.parts
        self.restarts = frozenset(key.restarts)
        self.counts: Counter[str] = Counter()

    def _name(self, index: int, cells: Sequence[Stored], first: str) -> str:
        values = [first, *(cell_text(cells[p]).strip() for p in self.parts)]
        if any(not value or " · " in value for value in values):
            raise LayoutRefusal(
                LAYOUT_SERIES_KEY_MISSING,
                f"Check the vessel labels on row {index + 1}.",
                {"reason": "series_key"},
            )
        name = " · ".join(values)
        return name

    def advance(self, index: int, cells: Sequence[Stored], first: str) -> None:
        self.counts[self._name(index, cells, first)] += 1

    def read(self, index: int, cells: Sequence[Stored], first: str) -> str:
        name = self._name(index, cells, first)
        if self.restarts:
            return f"{name} · run {self.counts[name] + 1}"
        return name


def joint_key(columns: Sequence[Column]) -> Keys | None:
    return next(
        (Keys(c) for c in columns if isinstance(c, SeriesKeyColumn) and (c.parts or c.restarts)),
        None,
    )


class RowSelection:
    def __init__(
        self, profile: LayoutProfile, missing: frozenset[str], refuse: Callable[..., LayoutRefusal]
    ) -> None:
        self.profile = profile
        self.missing = missing
        self._refuse = refuse
        self.identifier_positions = [
            p
            for p, c in enumerate(profile.columns)
            if c.role == "identifier" or c.role == "unread" and c.reason == "constant"
        ]
        self.key_position = next(iter(profile.positions("series_key")), None)
        self.keys = joint_key(profile.columns)
        self.identifiers: dict[int, tuple[int, str]] = {}
        self.first_key: tuple[int, str] | None = None

    def advance(self, index: int, cells: Sequence[Stored]) -> None:
        if self.keys is not None and index in self.keys.restarts:
            assert self.key_position is not None
            self.keys.advance(index, cells, cell_text(cells[self.key_position]).strip())

    def series_key(self, index: int, cells: Sequence[Stored]) -> str | None:
        for position in self.identifier_positions:
            text = cell_text(cells[position])
            if is_missing(text, self.missing):
                continue
            first = self.identifiers.setdefault(position, (index, text.strip()))
            if first[1] != text.strip():
                raise self._refuse(
                    LAYOUT_IDENTIFIER_CHANGED,
                    f"differs from {echo(first[1])!r} in row {first[0] + 1}",
                    index,
                    position,
                    text,
                    "identifier",
                    first_row=first[0] + 1,
                    first_value=echo(first[1]),
                )
        if self.key_position is None:
            return None
        text = cell_text(cells[self.key_position])
        if is_missing(text, self.missing):
            raise self._refuse(
                LAYOUT_SERIES_KEY_MISSING,
                "is missing, so the row belongs to no series",
                index,
                self.key_position,
                text,
                "series_key",
            )
        return self.keys.read(index, cells, text.strip()) if self.keys else text.strip()

    def selected(self, index: int, cells: Sequence[Stored]) -> bool:
        key = self.series_key(index, cells)
        if key is None:
            return True
        assert self.key_position is not None
        if self.profile.series is not None:
            return key == self.profile.series.select
        if self.first_key is None:
            self.first_key = (index, key)
        elif self.first_key[1] != key:
            raise self._refuse(
                LAYOUT_SEVERAL_SERIES,
                f"starts a second series after {echo(self.first_key[1])!r} in row "
                f"{self.first_key[0] + 1}, and the profile selects none",
                index,
                self.key_position,
                cell_text(cells[self.key_position]),
                "series_key",
                first_row=self.first_key[0] + 1,
                first_value=echo(self.first_key[1]),
            )
        return True


def combined(
    rows: Iterable[tuple[int, list[str]]],
    header: Sequence[str],
    positions: list[int],
    restarts: list[int],
    excluded: set[int],
) -> Question:
    first, *parts = positions
    key = SeriesKeyColumn(role="series_key", parts=tuple(parts), restarts=tuple(restarts))
    keys = Keys(key)
    labels: dict[str, None] = {}
    for i, r in rows:
        if i in keys.restarts:
            keys.advance(i, r, r[first].strip())
        if i not in excluded:
            labels[keys.read(i, r, r[first].strip())] = None
    name = " + ".join(header[p] for p in positions)
    sets = {f"columns.{p}": {"role": "unread", "reason": "text"} for p in parts}
    sets[f"columns.{first}"] = key.model_dump(mode="json")
    options = tuple(
        Option(f"group{i}", f"{name} = {label}", {**sets, "series": {"select": label}})
        for i, label in enumerate(labels)
    )
    evidence = tuple(Cell(i + 1, first, f"Row {i + 1} · new run") for i in restarts[:5])
    return Question("", "series", tuple(positions), options, evidence)
