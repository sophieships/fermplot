"""Clock breaks in a file's time columns, and the key columns whose values would explain them."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping, Sequence
from itertools import chain, islice

from app.core.layout_profile.column_names import SAMPLE_NAME, STATE_NAME, VESSEL_NAME
from app.core.layout_profile.columns import TimeEncoding
from app.core.layout_profile.draft_rows import too_many_labels
from app.core.layout_profile.grammar import LayoutProfile
from app.core.layout_profile.joint_keys import combined
from app.core.layout_profile.label_review import Clock, Labels, instants, sample_prefix, seed_stage
from app.core.layout_profile.proposal import Cell, Option, Question
from app.core.layout_profile.refusal import LAYOUT_SEVERAL_SERIES, LayoutRefusal, echo
from app.core.layout_profile.sniff import Sheet

MAX_CANDIDATES = 12
_GROUP = re.compile(r"^(?:site|block|strain|replicate)(?:[ _-]?(?:id|no|number))?$", re.I)
EVIDENCE_BREAKS = 5

MAX_LABELS = 65_536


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
        for clock, when in instants(clocks, decimal, tag, index, cells):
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
            for (clock, _), when in instants(clocks, decimal, tag, i, row):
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
            for clock, when in instants(clocks, decimal, tag, index, cells):
                if (prior := latest.get((clock, key))) is not None and when <= prior:
                    return False
                latest[clock, key] = when
                if len(latest) > MAX_LABELS:
                    raise too_many_labels()
        return True

    viable = [c for c in pool if (c in grouping and restart is None) or clean([c])]
    pool = [c for c in pool if c not in samples or c in viable]
    optional = (
        {
            c
            for c in samples - labels.repeated
            if len({sample_prefix(v) for v in distinct[c] if v}) == 1
        }
        if clocks and not breaks
        else set()
    )
    if complete and not breaks and tag is None:
        optional.update(
            c
            for c in grouping
            if STATE_NAME.fullmatch(header[c]) and not any(seed_stage(v) for v in distinct[c])
        )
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
        sample_fields = [p for p, name in enumerate(header) if SAMPLE_NAME.fullmatch(name.strip())]
        default = Option(
            "none",
            "One run · keep sample IDs"
            if len(sample_fields) == 1 and sample_fields == viable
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
