"""Clock breaks in a file's time columns, and the key columns whose values would explain them."""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass

from app.core.layout_profile.cells import is_missing, moment, read_time
from app.core.layout_profile.column_names import SAMPLE_NAME, VESSEL_NAME
from app.core.layout_profile.columns import TimeEncoding
from app.core.layout_profile.joint_keys import combined
from app.core.layout_profile.proposal import Cell, Option, Question

MAX_CANDIDATES = 12
_GROUP = re.compile(r"^(?:site|block|strain|replicate)(?:[ _-]?(?:id|no|number))?$", re.I)
EVIDENCE_BREAKS = 5
_NO_MARKERS: frozenset[str] = frozenset()

Rows = Mapping[int, list[str]]
Sequences = dict[tuple[int, str | None], list[tuple[int, float, str]]]


@dataclass(frozen=True)
class Break:
    """A time no later than the one before it on its clock.

    Attributes:
        row: The zero-based line of the time.
        previous: The zero-based line of the time before it on the clock.
        column: The time column's header position.
        text: The time cell.
        restart: Whether the time is earlier, not equal.
    """

    row: int
    previous: int
    column: int
    text: str
    restart: bool


def _sequences(
    rows: Rows, clocks: Mapping[int, TimeEncoding], decimal: str, tag: int | None
) -> Sequences:
    sequences: Sequences = {}
    for index, cells in rows.items():
        for position, encoding in clocks.items():
            text = cells[position]
            if is_missing(text, _NO_MARKERS):
                continue
            when = read_time(
                encoding, text, decimal=decimal, zone="UTC", row_number=index + 1, column_name=""
            )
            key = (position, None if tag is None else cells[tag].strip())
            sequences.setdefault(key, []).append((index, moment(when), text))
    return sequences


def _breaks(sequences: Sequences, rows: Rows, key: Callable[[list[str]], object]) -> list[Break]:
    found = []
    for clock, readings in sequences.items():
        last: dict[object, tuple[int, float]] = {}
        for index, when, text in readings:
            split = key(rows[index])
            previous = last.get(split)
            if previous is not None and when <= previous[1]:
                found.append(Break(index, previous[0], clock[0], text, when < previous[1]))
            last[split] = (index, when)
    return found


def _explains(breaks: Sequence[Break], rows: Rows, columns: Sequence[int]) -> int:
    return sum(
        any(rows[b.row][c].strip() != rows[b.previous][c].strip() for c in columns) for b in breaks
    )


def series_question(
    rows: Rows,
    clocks: Mapping[int, TimeEncoding],
    decimal: str,
    tag: int | None,
    candidates: Sequence[int],
    header: Sequence[str],
    labels: Collection[int],
) -> Question | None:
    """Ask about named groups, clock restarts and repeated times separated by a key."""
    sequences = _sequences(rows, clocks, decimal, tag)
    breaks = _breaks(sequences, rows, lambda _: None)
    restart = any(b.restart for b in breaks)
    identifiers = [
        i for i, h in enumerate(header) if VESSEL_NAME.fullmatch(h) or _GROUP.fullmatch(h)
    ]
    group = [i for i in identifiers if len({r[i] for r in rows.values()}) > 1] or identifiers[:1]
    if (
        group
        and (restart or len(group) > 1)
        and all(r[i].strip() for r in rows.values() for i in group)
    ):
        local = _breaks(sequences, rows, lambda r: tuple(r[c].strip() for c in group))
        starts = sorted({b.row for b in local if b.restart})
        zero = {i for readings in sequences.values() for i, t, _ in readings if t == 0}
        if zero.issuperset(starts) and (starts or (len(group) > 1 and not local)):
            return combined(rows, header, group, starts)
    distinct = {c: list(dict.fromkeys(rows[i][c].strip() for i in rows)) for c in candidates}
    named = {
        c
        for c in candidates
        if VESSEL_NAME.fullmatch(header[c].split(" / ")[-1]) and len(distinct[c]) > 1
    }
    samples = {c for c in candidates if SAMPLE_NAME.fullmatch(header[c])}
    grouping = named.union(c for c in labels if 1 < len(distinct[c]) <= len(rows) // 2)
    pool = [
        c
        for c in candidates
        if (
            bool(breaks) and "" not in distinct[c] and len(distinct[c]) > 1
            if c in samples
            else c in grouping or 1 < len(distinct[c]) <= len(breaks) + 1
        )
    ]
    pool.sort(key=lambda c: (c not in named, -_explains(breaks, rows, [c])))
    pool = pool[:MAX_CANDIDATES]

    def clean(columns: Sequence[int]) -> bool:
        return not _breaks(sequences, rows, lambda cells: tuple(cells[c].strip() for c in columns))

    viable = [c for c in pool if clean([c]) or (c in grouping and not restart)]
    pool = [c for c in pool if c not in samples or c in viable]
    if named.intersection(viable):
        viable = [c for c in viable if c not in samples or len(distinct[c]) < len(rows)]
    if not viable and not restart:
        return None
    options: list[Option] = []
    identifiers = {f"columns.{c}": {"role": "unread", "reason": "text"} for c in named}
    for c in viable:
        explained = _explains(breaks, rows, [c])
        for key in distinct[c]:
            if not key:
                continue
            sets = {
                **identifiers,
                f"columns.{c}": {"role": "series_key"},
                "series": {"select": key},
            }
            options.append(Option(f"{c}:{key}", f"{header[c]} = {key}", sets, explained))
    if not viable:
        for c in pool:
            options.append(Option(f"{c}", header[c], {}, _explains(breaks, rows, [c])))
    options.append(
        Option(
            "none",
            "No column names the series",
            {} if restart else {**identifiers, "series": None},
            0,
        )
    )
    columns = tuple(sorted(viable or pool))
    evidence = tuple(Cell(b.row + 1, b.column, b.text) for b in breaks[:EVIDENCE_BREAKS])
    return Question("", "series", columns, tuple(options), evidence)
