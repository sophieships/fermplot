"""Private answer keys and held-out files for the offline intake evaluation."""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, BeforeValidator, NonNegativeInt, PositiveInt

from app.core.digests import sha256_hex
from app.core.layout_profile import Known, LayoutProfile, ValueColumn, execute, fingerprint_layout
from scripts.synth_data.layouts import WORKBOOK_LAYOUTS, Layout, answers, files, render
from scripts.synth_data.run_table import RunTable, read_corpus
from tests.layout_profile_fixtures import HOURS, STRESS_ANSWERS, profile, stress_bytes, value
from tests.synth_layout_fixtures import (
    KEYS,
    PREVIEW_DIR,
    expected_channels,
    filename,
    renamed,
    twin,
    twin_files,
)


def _check_precision(value: object) -> object:
    if isinstance(value, str) and re.search(r":\d{2}[.,]\d{7}", value):
        raise ValueError(f"Key timestamp {value!r} exceeds microsecond precision")
    return value


@dataclass(frozen=True, slots=True)
class Reading:
    row: PositiveInt
    column: PositiveInt
    time_column: PositiveInt
    channel: str
    unit: str | None
    time: float | Annotated[AwareDatetime, BeforeValidator(_check_precision)]
    value: float | None


class Selection(BaseModel, extra="forbid"):
    sheet: str | None
    unread: list[PositiveInt]
    readings: list[Reading]


@dataclass(frozen=True)
class Case:
    file: str
    vessel: int
    group: str
    data: bytes
    layout: LayoutProfile | None
    timezone: str | None = "UTC"
    held_out: bytes | None = None
    meanings: dict[str, str] | None = None
    units: dict[str, str | None] | None = None
    unread: list[int] | None = None
    previous: Known[str] | None = None
    corrections: int | None = None
    seconds: float | None = None
    held_out_key: Selection | None = None


def _twin_time(run: RunTable, layout: Layout, hours: float) -> float | datetime:
    if KEYS[layout].hours_per_unit is None:
        return run.instant(hours)
    # The block writer converts binary hours to days. The delimited writer converts
    # decimal hours before rounding to binary64. Both can shift the last digit.
    if layout is Layout.VESSEL_BLOCKS:
        return hours / 24 * 24
    if layout is Layout.ELAPSED_DAYS:
        return float(Decimal(str(hours)) / 24) * 24
    if layout is Layout.ELAPSED_SECONDS:
        return float(Decimal(str(hours)) * 3600) / 3600
    return hours


def _block_times(run: RunTable) -> list[float]:
    return sorted({h for clock in run.clocks for h in clock.times})


def _twin_key(
    held: list[RunTable], layout: Layout, vessel: int, profile: LayoutProfile
) -> Selection:
    """Locate the twin's known points in source order without reading either export."""
    run = twin(held[vessel - 1])
    key = KEYS[layout]
    channels = expected_channels(run, key, vessel)
    if layout is Layout.LONG:
        points = [(h, name, unit, v) for name, unit, _, rows in channels for h, v in rows]
        points.sort(key=lambda point: point[0])
        return Selection(
            sheet=None,
            unread=[],
            readings=[
                Reading(i, 4, 2, name, unit, run.instant(h), v)
                for i, (h, name, unit, v) in enumerate(points, 2)
            ],
        )

    first = {
        Layout.PREAMBLE_UNITS_ROW: 6,
        Layout.WORKBOOK_TITLE_BLOCK: 8,
        Layout.WORKBOOK_MERGED_HEADER: 3,
    }.get(layout, 2)
    prior = held[: vessel - 1]
    if layout is Layout.STACKED:
        first += sum(max(len(clock.times) for clock in other.clocks) for other in prior)
    by_time = None
    if layout is Layout.VESSEL_BLOCKS:
        first = 9 + sum(len(_block_times(other)) + 4 for other in prior)
        by_time = {h: i for i, h in enumerate(_block_times(run), first)}
    elif key.clock is not None:
        by_time = {h: i for i, h in enumerate(run.clock_of(key.clock).times, first)}
    positions = profile.positions("time")
    if layout is Layout.VESSELS_SIDE_BY_SIDE:
        positions = positions[sum(len(other.clocks) for other in prior) :]
    readings = []
    header = profile.read_header()
    for name, unit, _, values in channels:
        pos = header.index(name)
        column = profile.columns[pos]
        assert isinstance(column, ValueColumn)
        clock = column.time_column
        if by_time is not None:
            rows = [by_time[hours] for hours, _ in values]
        else:
            # Elapsed hours can repeat. Blank cells still occupy their own source rows.
            axis = run.clocks[positions.index(clock)]
            rows = [i for i, row in enumerate(axis.rows, first) if row[pos - clock - 1] is not None]
        for row, (hours, numeric) in zip(rows, values, strict=True):
            when = _twin_time(run, layout, hours)
            readings.append(Reading(row, pos + 1, clock + 1, name, unit, when, numeric))
    readings.sort(key=lambda reading: (reading.row, reading.column))
    sheet = None
    if layout in WORKBOOK_LAYOUTS:
        sheet = run.name if layout is Layout.WORKBOOK_SHEETS else "Data"
    return Selection(sheet=sheet, unread=[], readings=readings)


def generated(runs: list[RunTable], layout: Layout) -> Iterator[Case]:
    for number, held in enumerate(files(runs, layout), 1):
        data, second = twin_files(held, layout)
        name = f"{list(Layout).index(layout) + 1:02}-{number:02}{Path(filename(layout)).suffix}"
        for vessel, key in enumerate(answers(held, layout), 1):
            channels = list(expected_channels(key.run, KEYS[layout], vessel))
            yield Case(
                name,
                vessel,
                layout.value,
                data,
                key.profile,
                key.timezone,
                second,
                held_out_key=_twin_key(held, layout, vessel, key.profile),
                meanings={label: meaning for label, _, meaning, _ in channels},
                units={label: unit for label, unit, _, _ in channels},
                unread=[],
            )


def examples() -> Iterator[Case]:
    for number, (name, profiles) in enumerate(STRESS_ANSWERS.items(), 1):
        for vessel, expected in enumerate(profiles or (None,), 1):
            yield Case(
                f"stress-{number:02}.csv",
                vessel,
                name,
                stress_bytes(name),
                expected,
                unread=[] if expected else None,
            )
    yield Case("text.csv", 1, "unsupported", b"no table\x00", None)
    yield Case(
        "rows.csv",
        1,
        "unread rows",
        b"Event,Time (h),Mass (g)\nA,0,3\nFeed,,2\nB,1,4\n",
        profile(
            ["Event", "Time (h)", "Mass (g)"],
            [{"role": "unread", "reason": "text"}, HOURS, value(1)],
            unread_rows={"column": 0, "texts": ["Feed"]},
        ),
        unread=[3],
    )
    runs = read_corpus(PREVIEW_DIR)
    for layout in Layout:
        yield from generated(runs, layout)
    held = files(runs, Layout.TIDY)[0]
    first = answers(held, Layout.TIDY)[0]
    result = execute(render(held, Layout.TIDY), first.profile, timezone=first.timezone)
    previous = Known(
        "prior", first.profile, fingerprint_layout(result["metadata"]["layout_signature"])
    )
    changed = [renamed(run) for run in held]
    revision = next(generated(changed, Layout.TIDY))
    yield Case(
        "revision.csv",
        1,
        "partial match",
        revision.data,
        revision.layout,
        held_out=revision.held_out,
        held_out_key=revision.held_out_key,
        unread=[],
        previous=previous,
    )


class Pilot(BaseModel, extra="forbid"):
    source: str
    software: str
    version: str
    sharing_terms: str | None = None
    previous: Known[str] | None = None
    file: str
    vessel: PositiveInt
    layout: LayoutProfile | None
    timezone: str | None = None
    held_out: str | None = None
    held_out_key: Selection | None = None
    meanings: dict[str, str] | None = None
    units: dict[str, str | None] | None = None
    unread: list[PositiveInt] | None = None
    corrections: NonNegativeInt | None = None
    proposed_at: AwareDatetime | None = None
    approved_at: AwareDatetime | None = None


def pilot_cases(ledger: Path) -> list[Case]:
    """Keep each file in one source/software/version group and one side of the split."""
    assigned: dict[str, tuple[str, str]] = {}
    cases = []
    for line in ledger.read_bytes().splitlines():
        entry = Pilot.model_validate_json(line)
        group = " / ".join((entry.source, entry.software, entry.version))
        data = (ledger.parent / entry.file).read_bytes()
        second = (
            (ledger.parent / entry.held_out).read_bytes() if entry.held_out is not None else None
        )
        if entry.held_out_key is not None and second is None:
            raise ValueError(f"{entry.file} needs a held-out export for its key")
        for role, content in (("example", data), ("held-out", second)):
            if content is not None:
                slot = group, role
                if assigned.setdefault(sha256_hex(content), slot) != slot:
                    raise ValueError(
                        f"{entry.file} reuses bytes across groups or the held-out split"
                    )
        seconds = None
        if entry.approved_at is not None:
            if entry.proposed_at is None or entry.approved_at < entry.proposed_at:
                raise ValueError(f"{entry.file} needs a proposal time before approval")
            seconds = (entry.approved_at - entry.proposed_at).total_seconds()
        cases.append(
            Case(
                Path(entry.file).name,
                entry.vessel,
                group,
                data,
                entry.layout,
                entry.timezone,
                second,
                entry.meanings,
                entry.units,
                entry.unread,
                held_out_key=entry.held_out_key,
                previous=entry.previous,
                corrections=entry.corrections,
                seconds=seconds,
            )
        )
    return cases
