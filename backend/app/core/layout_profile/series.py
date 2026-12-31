"""Clock breaks in a file's time columns, and the key columns whose values would explain them."""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Iterator, Mapping, Sequence
from itertools import chain, combinations, islice

from app.core.layout_profile.cells import CellRejected, is_missing, join_clock, moment, read_time
from app.core.layout_profile.clock_review import FIRST_YEAR
from app.core.layout_profile.columns import TimeEncoding, Timestamp
from app.core.layout_profile.draft_rows import too_many_labels
from app.core.layout_profile.grammar import LayoutProfile
from app.core.layout_profile.proposal import Cell, Option, Question
from app.core.layout_profile.refusal import LAYOUT_SEVERAL_SERIES, LayoutRefusal, echo
from app.core.layout_profile.sample_groups import sample_column
from app.core.layout_profile.sniff import Sheet
from app.core.strict_timestamp import ParsedTimestamp

MAX_CANDIDATES = 12
MAX_PAIRED = 6
EVIDENCE_BREAKS = 5
_NO_MARKERS: frozenset[str] = frozenset()

MAX_LABELS = 65_536
Clock = tuple[int, str | None]


def series_question(
    sheet: Sheet,
    clocks: Mapping[int, TimeEncoding],
    decimal: str,
    tag: int | None,
    candidates: Sequence[int],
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
    header = sheet.header

    def instants(index: int, cells: list[str]) -> Iterator[tuple[Clock, float]]:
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
            # A reset reaches clock review before it can be mistaken for a second vessel.
            if isinstance(when, ParsedTimestamp) and when.utc.year < FIRST_YEAR:
                continue
            yield (position, None if tag is None else cells[tag].strip()), moment(when)

    distinct: dict[int, dict[str, None]] = {c: {} for c in candidates}
    last: dict[Clock, tuple[float, list[str]]] = {}
    shown: dict[Clock, list[Cell]] = {}
    explained: Counter[int] = Counter()
    count = breaks = 0
    restart = None
    for index, cells in sheet.all_rows():
        count += 1
        for c, values in distinct.items():
            if len(values) <= MAX_LABELS:
                values[cells[c].strip()] = None
        for clock, when in instants(index, cells):
            previous = last.get(clock)
            if previous is None:
                if len(last) >= MAX_LABELS:
                    raise too_many_labels()
                shown[clock] = []
            elif when <= previous[0]:
                if when < previous[0] and restart is None:
                    restart = index + 1
                breaks += 1
                if len(shown[clock]) < EVIDENCE_BREAKS:
                    shown[clock].append(Cell(index + 1, clock[0], cells[clock[0]]))
                for c in candidates:
                    if cells[c].strip() != previous[1][c].strip():
                        explained[c] += 1
            last[clock] = when, cells
    samples = any(sample_column(h) for h in header)
    if samples:

        def returns(c: int) -> bool:
            if header[c].casefold() in {"vessel", "vessel id", "reactor", "tank", "well"}:
                return True
            if not sample_column(header[c]):
                return False
            first = {}
            for _, row in sheet.all_rows():
                key = tuple(row[p] for p in clocks)
                if all(key) and first.setdefault(row[c], key) != key:
                    return True
            return False

        candidates = [c for c in candidates if returns(c)]
        labels = candidates
    grouping = [
        c for c in labels if 1 < len(distinct[c]) and (samples or len(distinct[c]) <= count // 2)
    ]
    pool = [c for c in candidates if c in grouping or 1 < len(distinct[c]) <= breaks + 1]
    if any(len(distinct[c]) > MAX_LABELS for c in pool):
        raise too_many_labels()
    pool.sort(key=lambda c: -explained[c])
    pool = pool[:MAX_CANDIDATES]

    def clean(columns: Sequence[int]) -> bool:
        latest: dict[tuple[Clock, tuple[str, ...]], float] = {}
        for index, cells in sheet.all_rows():
            key = tuple(cells[c].strip() for c in columns)
            for clock, when in instants(index, cells):
                if (prior := latest.get((clock, key))) is not None and when <= prior:
                    return False
                latest[clock, key] = when
                if len(latest) > MAX_LABELS:
                    raise too_many_labels()
        return True

    viable = [c for c in pool if (c in grouping and restart is None) or clean([c])]
    if not viable and restart is None:
        return None
    options: list[Option] = []
    for c in viable:
        for key in distinct[c]:
            sets = {f"columns.{c}": {"role": "series_key"}, "series": {"select": key}}
            options.append(Option(f"{c}:{key}", f"{header[c]} = {key}", sets, explained[c]))
    if not viable:
        paired = [pair for pair in combinations(pool[:MAX_PAIRED], 2) if clean(pair)]
        for a, b in paired:
            # A clean pair must distinguish every consecutive break.
            options.append(Option(f"{a}+{b}", f"{header[a]} + {header[b]}", {}, breaks))
        for c in pool:
            options.append(Option(f"{c}", header[c], {}, explained[c]))
    if restart is None:
        options.append(Option("none", "No column names the series", {"series": None}, 0))
    elif not viable:
        options.insert(
            0,
            Option(
                "split",
                f"Time goes back at row {restart}. "
                "Split the file there or add a column that names the run.",
                {},
            ),
        )
    columns = tuple(sorted(viable or pool))
    evidence = tuple(islice(chain.from_iterable(shown.values()), EVIDENCE_BREAKS))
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
