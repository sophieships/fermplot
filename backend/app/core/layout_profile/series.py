"""Clock breaks in a file's time columns, and the key columns whose values would explain them."""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import combinations

from app.core.layout_profile.cells import CellRejected, is_missing, join_clock, moment, read_time
from app.core.layout_profile.clock_review import FIRST_YEAR
from app.core.layout_profile.columns import TimeEncoding, Timestamp
from app.core.layout_profile.grammar import LayoutProfile
from app.core.layout_profile.proposal import Cell, Option, Question
from app.core.layout_profile.refusal import LAYOUT_SEVERAL_SERIES, LayoutRefusal, echo
from app.core.strict_timestamp import ParsedTimestamp

_FIRST_INSTANT = moment(ParsedTimestamp(datetime(FIRST_YEAR, 1, 1, tzinfo=UTC), "UTC", None))
MAX_CANDIDATES = 12
MAX_PAIRED = 6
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
            if isinstance(encoding, Timestamp) and encoding.clock_column is not None:
                text = join_clock(text, cells[encoding.clock_column])
            try:
                when = read_time(
                    encoding,
                    text,
                    decimal=decimal,
                    zone="UTC",
                    row_number=index + 1,
                    column_name="",
                )
            except CellRejected:
                continue
            key = (position, None if tag is None else cells[tag].strip())
            sequence = sequences.setdefault(key, [])
            # A reset must reach clock review before it can be mistaken for a second vessel.
            if (
                isinstance(when, ParsedTimestamp)
                and when.utc.year < FIRST_YEAR
                and sequence
                and sequence[-1][1] >= _FIRST_INSTANT
            ):
                continue
            sequence.append((index, moment(when), text))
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
    """Return the series question a file's clock breaks raise, or None when they raise none.

    A restart always raises it, and so does a ``labels`` column whose few values change.
    Repeated times raise it only when a candidate column splits the clocks into series
    without a break; otherwise they are read as written. Each option names a key column
    and the series it selects; keys grammar 1 cannot express, a column that splits only
    some breaks or a pair of columns, are offered without fields, with the number of
    breaks each explains.
    """
    sequences = _sequences(rows, clocks, decimal, tag)
    breaks = _breaks(sequences, rows, lambda _: None)
    restart = any(b.restart for b in breaks)
    distinct = {c: list(dict.fromkeys(rows[i][c].strip() for i in rows)) for c in candidates}
    grouping = [c for c in labels if 1 < len(distinct[c]) <= len(rows) // 2]
    pool = [c for c in candidates if c in grouping or 1 < len(distinct[c]) <= len(breaks) + 1]
    pool.sort(key=lambda c: -_explains(breaks, rows, [c]))
    pool = pool[:MAX_CANDIDATES]

    def clean(columns: Sequence[int]) -> bool:
        return not _breaks(sequences, rows, lambda cells: tuple(cells[c].strip() for c in columns))

    viable = [c for c in pool if clean([c]) or (c in grouping and not restart)]
    if not viable and not restart:
        return None
    options: list[Option] = []
    for c in viable:
        explained = _explains(breaks, rows, [c])
        for key in distinct[c]:
            sets = {f"columns.{c}": {"role": "series_key"}, "series": {"select": key}}
            options.append(Option(f"{c}:{key}", f"{header[c]} = {key}", sets, explained))
    if not viable:
        paired = [pair for pair in combinations(pool[:MAX_PAIRED], 2) if clean(pair)]
        for a, b in paired:
            explained = _explains(breaks, rows, [a, b])
            options.append(Option(f"{a}+{b}", f"{header[a]} + {header[b]}", {}, explained))
        for c in pool:
            options.append(Option(f"{c}", header[c], {}, _explains(breaks, rows, [c])))
    options.append(
        Option("none", "No column names the series", {} if restart else {"series": None}, 0)
    )
    columns = tuple(sorted(viable or pool))
    evidence = tuple(Cell(b.row + 1, b.column, b.text) for b in breaks[:EVIDENCE_BREAKS])
    return Question("", "series", columns, tuple(options), evidence)


def require_one_label(profile: LayoutProfile) -> None:
    """Refuse multiple series labels without a selection."""
    labels = profile.labels()
    if profile.series is None and len(set(labels.values())) > 1:
        first, *rest = labels.items()
        second = next(item for item in rest if item[1] != first[1])
        raise LayoutRefusal(
            LAYOUT_SEVERAL_SERIES,
            f"Value column {second[0]} declares the series {echo(second[1])!r} after "
            f"{echo(first[1])!r}, and the profile selects none",
            {
                "column": echo(profile.read_header()[second[0]]),
                "column_position": second[0],
                "value": echo(second[1]),
                "first_value": echo(first[1]),
            },
        )
