"""Clock breaks in a file's time columns, and the key columns whose values would explain them."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from itertools import chain, islice

from app.core.layout_profile.cells import CellRejected, is_missing, join_clock, moment, read_time
from app.core.layout_profile.clock_review import FIRST_YEAR
from app.core.layout_profile.column_names import SAMPLE_NAME, STATE_NAME, VESSEL_NAME
from app.core.layout_profile.columns import TimeEncoding, Timestamp
from app.core.layout_profile.draft_rows import too_many_labels
from app.core.layout_profile.grammar import LayoutProfile
from app.core.layout_profile.joint_keys import combined
from app.core.layout_profile.label_review import Labels
from app.core.layout_profile.proposal import Cell, Option, Question
from app.core.layout_profile.refusal import LAYOUT_SEVERAL_SERIES, LayoutRefusal, echo
from app.core.layout_profile.sniff import Sheet
from app.core.strict_timestamp import ParsedTimestamp

MAX_CANDIDATES = 12
_GROUP = re.compile(r"^(?:site|block|strain|replicate)(?:[ _-]?(?:id|no|number))?$", re.I)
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
    labels: Labels,
) -> Question | None:
    """Offer keys for varying labels even when the clock never breaks."""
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

    identifiers = [
        i for i, h in enumerate(header) if VESSEL_NAME.fullmatch(h) or _GROUP.fullmatch(h)
    ]
    distinct: dict[int, dict[str, None]] = {c: {} for c in [*candidates, *identifiers]}
    last: dict[Clock, tuple[float, list[str]]] = {}
    shown: dict[Clock, list[Cell]] = {}
    explained: Counter[int] = Counter()
    samples = {c for c in candidates if SAMPLE_NAME.fullmatch(header[c].split(" / ")[-1])}
    returns = set(identifiers)
    first: dict[tuple[int, str], tuple[str, ...]] = {}
    breaks = 0
    restart = None
    complete = len(clocks) == 1
    for index, cells in sheet.all_rows():
        if index in labels.excluded:
            continue
        if clocks and not any(cells[p].strip() for p in clocks):
            complete = False
            continue
        if samples:
            instant = tuple(cells[p] for p in clocks)
            for c in samples - returns:
                label = cells[c].strip()
                if label and len(distinct[c]) <= MAX_LABELS:
                    if first.setdefault((c, label), instant) != instant:
                        returns.add(c)
        for c, values in distinct.items():
            if len(values) <= MAX_LABELS:
                values[cells[c].strip()] = None
        valid = False
        for clock, when in instants(index, cells):
            valid = True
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
        complete &= valid
    group = [c for c in identifiers if len(distinct[c]) > 1] or identifiers[:1]
    if group and all("" not in distinct[c] for c in group):
        starts = []
        prior = {}
        for i, row in sheet.all_rows():
            if i in labels.references:
                continue
            key = tuple(row[c].strip() for c in group)
            for (clock, _), when in instants(i, row):
                if when == 0 and prior.get((key, clock), 0) > 0:
                    if not starts or starts[-1] != i:
                        starts.append(i)
                prior[key, clock] = when
        if starts or len(group) > 1:
            return combined(
                ((i, row) for i, row in sheet.all_rows() if i not in labels.references),
                header,
                group,
                starts,
                labels.excluded,
            )
    named = {
        c
        for c in candidates
        if VESSEL_NAME.fullmatch(header[c].split(" / ")[-1]) and len(distinct[c]) > 1
    }
    grouping = named.union(c for c in labels.columns if len(distinct[c].keys() - {""}) > 1)
    pool = [
        c
        for c in candidates
        if c in grouping or ("" not in distinct[c] and 1 < len(distinct[c]) <= breaks + 1)
    ]
    if samples:
        # A specimen code does not disqualify a separate label that explains a clock reset.
        pool = [
            c
            for c in pool
            if c in returns
            or (c in labels.columns and header[c].casefold() == "unit")
            or (restart is not None and c in grouping and c not in samples)
            or (restart is None and (c in samples or STATE_NAME.fullmatch(header[c])))
        ]
    if any(len(distinct[c]) > MAX_LABELS for c in pool):
        raise too_many_labels()
    if len(grouping) > MAX_CANDIDATES:
        raise too_many_labels()
    pool.sort(key=lambda c: (c not in grouping, c not in named, -explained[c]))
    pool = pool[:MAX_CANDIDATES]

    def clean(columns: Sequence[int]) -> bool:
        latest: dict[tuple[Clock, tuple[str, ...]], float] = {}
        for index, cells in sheet.all_rows():
            if index in labels.excluded:
                continue
            key = tuple(cells[c].strip() for c in columns)
            for clock, when in instants(index, cells):
                if (prior := latest.get((clock, key))) is not None and when <= prior:
                    return False
                latest[clock, key] = when
                if len(latest) > MAX_LABELS:
                    raise too_many_labels()
        return True

    viable = [c for c in pool if (c in grouping and restart is None) or clean([c])]
    pool = [c for c in pool if c not in samples or c in viable]
    optional = (
        samples - labels.repeated
        if clocks and (restart is None or set(viable) - samples)
        else set()
    )
    if complete and not breaks and tag is None:
        optional.update(c for c in grouping if STATE_NAME.fullmatch(header[c]))
    if any(c not in optional for c in viable):
        viable = [c for c in viable if c not in optional]
    if not viable and restart is None:
        return None
    options: list[Option] = []
    for c in viable:
        for key in distinct[c]:
            if not key:
                continue
            sets = {
                f"columns.{c}": {"role": "series_key"},
                "series": {"select": key},
            }
            options.append(Option(f"{c}:{key}", f"{header[c]} = {key}", sets, explained[c]))
    if not viable:
        for c in pool:
            options.append(Option(f"{c}", header[c], {}, explained[c]))
    if restart is None:
        options.append(Option("none", "Read these labels as one series", {"series": None}, 0))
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
    if viable and optional.issuperset(viable):
        columns = tuple(sorted(viable))
        default = Option(
            "none",
            "One run · keep sample IDs"
            if all(SAMPLE_NAME.fullmatch(header[c]) for c in columns)
            else "One run",
            {"series": None},
        )
        shown_labels = tuple(
            Cell(sheet.header_index + 1, c, ", ".join(k for k in distinct[c] if k)) for c in columns
        )
        labels.defaults.append(
            Question("series", "series", columns, (default, *options[:-1]), shown_labels)
        )
        return None
    columns = tuple(sorted(viable or pool))
    evidence = tuple(islice(chain.from_iterable(shown.values()), EVIDENCE_BREAKS))
    if not evidence:
        evidence = tuple(
            Cell(i + 1, p, row[p]) for i, row in islice(sheet.all_rows(), 2) for p in columns
        )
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
