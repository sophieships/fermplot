"""Generated runs rendered as twin files of one layout, and a file's draft and matches offline."""

import dataclasses
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app.core.layout_profile.matching import Known, Matches, match
from app.core.layout_profile.proposer import propose_sheet
from app.core.layout_profile.refusal import LayoutRefusal
from app.core.layout_profile.sniff import read_sheet
from app.core.layout_profile.workbook_proposer import propose_workbook
from app.core.layout_profile.workbook_survey import survey_workbook
from scripts.synth_data.layouts import WORKBOOK_LAYOUTS, Layout, render
from scripts.synth_data.run_table import RunTable, read_corpus, split_unit

PREVIEW_DIR = Path(__file__).resolve().parents[1] / "sample-data" / "v3" / "company_history_preview"


@pytest.fixture(scope="module")
def preview() -> list[RunTable]:
    """Return the known values of the committed preview corpus."""
    return read_corpus(PREVIEW_DIR)


def twin(run: RunTable) -> RunTable:
    """Return the run with other readings and a later start, under the same names and times."""
    clocks = tuple(
        dataclasses.replace(
            clock,
            rows=tuple(
                tuple(None if value is None else round(value * 1.07 + 0.013, 6) for value in row)
                for row in clock.rows
            ),
        )
        for clock in run.clocks
    )
    return dataclasses.replace(run, start=run.start + timedelta(days=9, hours=5), clocks=clocks)


def renamed(run: RunTable) -> RunTable:
    """Return the run with its first clock's second metric named ``<name> probe``."""
    clock = run.clocks[0]
    metrics = (clock.metrics[0], f"{clock.metrics[1]} probe", *clock.metrics[2:])
    return dataclasses.replace(
        run, clocks=(dataclasses.replace(clock, metrics=metrics), *run.clocks[1:])
    )


def twin_files(held: list[RunTable], layout: Layout) -> tuple[bytes, bytes]:
    """Return a layout's file of the runs, and the file of their twins."""
    return render(held, layout), render([twin(run) for run in held], layout)


def filename(layout: Layout) -> str:
    """Return a file name a layout's container admits."""
    return "export.xlsx" if layout in WORKBOOK_LAYOUTS else "export.csv"


def matched(data: bytes, known: list[Known], *, workbook: bool) -> Matches:
    """Match a file to reviewed layouts with the draft an inspection would give it.

    An inspection that refuses the draft can still identify an exact match.
    """
    if workbook:
        survey = None
        try:
            survey = survey_workbook(data)
            drafted = propose_workbook(data, survey, None, None)
        except LayoutRefusal:
            return match(data, known, survey=survey) if survey else Matches()
        return match(data, known, survey=survey, draft=drafted.table, proposal=drafted.proposal)
    try:
        draft = read_sheet(data)
    except LayoutRefusal:
        return match(data, known)
    return match(data, known, draft=draft, proposal=propose_sheet(draft))


Readings = dict[tuple[str, str | None], list[tuple[float | datetime, float]]]


@dataclass(frozen=True)
class Key:
    """What one layout's file reads back to, declared apart from its writer.

    The writer keeps its own copy of these choices, so a writer bug cannot move the
    expectation with it.

    Attributes:
        hours_per_unit: The hours one number of the elapsed time column stands for, or None
            where the file writes timestamps, which are compared as UTC instants.
        label: A column's name from a metric's name and its unit as written; a metric
            with no unit is named by its name alone.
        named: The name a metric's column gives it, from the metric's name, the run's and
            the vessel's number, its place among the runs of its file counted from 1.
        units: The run's units the file spells differently.
        clock: The metric whose clock is the only one the file writes; None for every clock.
        reading: The suffix a column of a metric's own readings adds to its name.
        setpoints: The metrics whose recorded setpoint the file writes as ``<name>.SP``.
        outputs: The metrics the file writes as ``<loop>.Out``, with the loop of each.
    """

    hours_per_unit: float | None
    label: str = "{name} ({unit})"
    named: str = "{name}"
    units: Mapping[str, str] = field(default_factory=dict)
    clock: str | None = None
    reading: str = ""
    setpoints: tuple[str, ...] = ()
    outputs: Mapping[str, str] = field(default_factory=dict)


KEYS = {
    Layout.TIDY: Key(hours_per_unit=1),
    Layout.EUROPEAN: Key(hours_per_unit=None, units={"C": "°C", "um": "µm"}),
    Layout.PREAMBLE_UNITS_ROW: Key(hours_per_unit=1, label="{name}"),
    Layout.TAB_UTF16: Key(hours_per_unit=1, label="{name} [{unit}]"),
    Layout.LONG: Key(hours_per_unit=None, label="{name}"),
    Layout.ELAPSED_DAYS: Key(hours_per_unit=24),
    Layout.ELAPSED_SECONDS: Key(hours_per_unit=1 / 3600),
    Layout.VENDOR: Key(
        hours_per_unit=None,
        label="{name} [{unit}]",
        clock="Temperature (C)",
        reading=".PV",
        setpoints=("Temperature (C)", "pH", "DO (%)"),
        outputs={"Base Weight (kg)": "pH", "Agitation (RPM)": "DO (%)"},
    ),
    Layout.STACKED: Key(hours_per_unit=1),
    Layout.VESSELS_SIDE_BY_SIDE: Key(hours_per_unit=1, named="{name} {run}"),
    Layout.VESSEL_BLOCKS: Key(
        hours_per_unit=24,
        label="{name} [{unit}]",
        named="Unit {vessel}.{name}",
        units={"C": "°C"},
        reading=".PV",
        setpoints=("Temperature (C)", "pH", "DO (%)"),
    ),
    Layout.WORKBOOK_TITLE_BLOCK: Key(hours_per_unit=1),
    Layout.WORKBOOK_MERGED_HEADER: Key(hours_per_unit=1, label="Readings ({unit}) / {name}"),
    Layout.WORKBOOK_TYPED_DATES: Key(hours_per_unit=None),
    Layout.WORKBOOK_TYPED_DURATIONS: Key(hours_per_unit=1),
    Layout.WORKBOOK_SHEETS: Key(hours_per_unit=1),
    Layout.WORKBOOK_FORMULAS: Key(hours_per_unit=1),
}


def expected_channels(
    run: RunTable, key: Key, vessel: int
) -> Iterator[tuple[str, str | None, str, list[tuple[float, float]]]]:
    """Yield the source label, written unit, channel meaning and known points per channel."""
    for clock in run.clocks if key.clock is None else (run.clock_of(key.clock),):
        for metric in clock.metrics:
            name, unit = split_unit(metric)
            spelled = None if unit is None else key.units.get(unit, unit)
            named = key.named.format(name=name, run=run.name, vessel=vessel)
            columns = [(named + key.reading, clock.readings(metric))]
            if metric in key.outputs:
                columns = [(split_unit(key.outputs[metric])[0] + ".Out", clock.readings(metric))]
            elif metric in key.setpoints:
                setpoints = [(hours, run.setpoint(metric, hours)) for hours in clock.times]
                columns.append((named + ".SP", setpoints))
            for column, points in columns:
                label = column if spelled is None else key.label.format(name=column, unit=spelled)
                if points:
                    yield (
                        label,
                        spelled,
                        name + (" setpoint" if column.endswith(".SP") else ""),
                        points,
                    )


def expected_readings(
    run: RunTable, key: Key, *, written: bool = False, vessel: int = 1
) -> Readings:
    def when(hours: float) -> float | datetime:
        if key.hours_per_unit is None:
            return run.instant(hours)
        return hours / key.hours_per_unit if written else hours

    expected: Readings = {}
    for label, spelled, _, points in expected_channels(run, key, vessel):
        expected[(label, spelled)] = sorted((when(h), value) for h, value in points)
    return expected
