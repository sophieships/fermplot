"""Every layout a generated run is rendered in reads back, under its answer profile, to the run."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import pytest

from app.core.layout_profile.executor import execute
from app.core.layout_profile.grammar import Elapsed, LayoutProfile, TimeColumn
from scripts.synth_data.layouts import Layout, answers, files, render
from scripts.synth_data.models import SyntheticRunManifest
from scripts.synth_data.run_table import RunTable, read_corpus, split_unit

pytestmark = pytest.mark.synth

PREVIEW_DIR = Path(__file__).resolve().parents[1] / "sample-data" / "v3" / "company_history_preview"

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
        units: The run's units the file spells differently.
        clock: The metric whose clock is the only one the file writes; None for every clock.
        reading: The suffix a column of a metric's own readings adds to its name.
        setpoints: The metrics whose recorded setpoint the file writes as ``<name>.SP``.
        outputs: The metrics the file writes as ``<loop>.Out``, with the loop of each.
    """

    hours_per_unit: float | None
    label: str = "{name} ({unit})"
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
    Layout.WORKBOOK_TITLE_BLOCK: Key(hours_per_unit=1),
    Layout.WORKBOOK_MERGED_HEADER: Key(hours_per_unit=1, label="Readings ({unit}) / {name}"),
    Layout.WORKBOOK_TYPED_DATES: Key(hours_per_unit=None),
    Layout.WORKBOOK_TYPED_DURATIONS: Key(hours_per_unit=1),
    Layout.WORKBOOK_SHEETS: Key(hours_per_unit=1),
    Layout.WORKBOOK_FORMULAS: Key(hours_per_unit=1),
}


@pytest.fixture(scope="module")
def preview() -> list[RunTable]:
    """Return the known values of the committed preview corpus."""
    return read_corpus(PREVIEW_DIR)


def _expected(run: RunTable, key: Key, *, written: bool = False) -> Readings:
    def when(hours: float) -> float | datetime:
        if key.hours_per_unit is None:
            return run.instant(hours)
        return hours / key.hours_per_unit if written else hours

    expected: Readings = {}
    for clock in run.clocks if key.clock is None else (run.clock_of(key.clock),):
        for metric in clock.metrics:
            name, unit = split_unit(metric)
            spelled = None if unit is None else key.units.get(unit, unit)
            columns = [(name + key.reading, clock.readings(metric))]
            if metric in key.outputs:
                columns = [(split_unit(key.outputs[metric])[0] + ".Out", clock.readings(metric))]
            elif metric in key.setpoints:
                setpoints = [(hours, run.setpoint(metric, hours)) for hours in clock.times]
                columns.append((name + ".SP", setpoints))
            for column, points in columns:
                label = column if spelled is None else key.label.format(name=column, unit=spelled)
                if points:
                    expected[(label, spelled)] = sorted((when(h), value) for h, value in points)
    return expected


def _observed(data: bytes, profile: LayoutProfile, timezone: str | None) -> Readings:
    result = execute(data, profile, timezone=timezone)
    assert result["success"], (result.get("error_code"), result.get("error"))
    observed: Readings = {}
    for record in result["raw_records"]:
        time = record["time_hours"] if record["ts_utc"] is None else record["ts_utc"]
        channel = (record["column_name"], record["unit_raw"])
        observed.setdefault(channel, []).append((time, record["value_numeric"]))
    return {channel: sorted(points) for channel, points in observed.items()}


def _assert_reads_back(observed: Readings, expected: Readings) -> None:
    assert observed.keys() == expected.keys()
    for channel, points in expected.items():
        assert [value for _, value in observed[channel]] == [value for _, value in points], channel
        times = [time for time, _ in observed[channel]]
        known = [time for time, _ in points]
        if isinstance(known[0], datetime):
            assert times == known, channel
        else:
            assert times == pytest.approx(known, rel=1e-12, abs=0), channel


def _in_hours(profile: LayoutProfile) -> LayoutProfile:
    hours = Elapsed(kind="elapsed", unit="h")
    columns = tuple(
        column.model_copy(update={"time": hours}) if isinstance(column, TimeColumn) else column
        for column in profile.columns
    )
    return profile.model_copy(update={"columns": columns})


@pytest.mark.parametrize("layout", list(Layout))
def test_layout_reads_back_to_the_runs_known_values(
    preview: list[RunTable], layout: Layout
) -> None:
    """The answer profile reads every preview run back to its values, units and times."""
    for held in files(preview, layout):
        data = render(held, layout)
        for answer in answers(held, layout):
            observed = _observed(data, answer.profile, answer.timezone)
            _assert_reads_back(observed, _expected(answer.run, KEYS[layout]))


@pytest.mark.parametrize(
    "layout", [layout for layout, key in KEYS.items() if key.hours_per_unit is not None]
)
def test_elapsed_layout_counts_time_in_its_own_unit(
    preview: list[RunTable], layout: Layout
) -> None:
    """Read as plain hours, the time column holds the run's hours over the unit's hours."""
    for held in files(preview, layout):
        data = render(held, layout)
        for answer in answers(held, layout):
            observed = _observed(data, _in_hours(answer.profile), answer.timezone)
            _assert_reads_back(observed, _expected(answer.run, KEYS[layout], written=True))


@pytest.mark.parametrize("layout", [Layout.STACKED, Layout.WORKBOOK_SHEETS])
def test_several_run_files_hold_every_run_and_share_files_between_vessels(
    preview: list[RunTable], layout: Layout
) -> None:
    """Every preview run is written once, and some file holds several vessels."""
    stacks = files(preview, layout)
    assert sorted(run.name for held in stacks for run in held) == sorted(r.name for r in preview)
    assert any(len(held) > 1 for held in stacks)


def test_tidy_layout_writes_the_generators_csv(preview: list[RunTable]) -> None:
    """The tidy layout is the generator's own upload CSV, byte for byte."""
    lines = (PREVIEW_DIR / "manifest.jsonl").read_text().splitlines()
    entries = [SyntheticRunManifest.model_validate_json(line) for line in lines if line.strip()]
    for run, entry in zip(preview, entries, strict=True):
        assert render([run], Layout.TIDY) == (PREVIEW_DIR / entry.csv_path).read_bytes()


def test_a_file_holds_one_run_unless_it_stacks_vessels(preview: list[RunTable]) -> None:
    """Only the stacked layout and the workbook of sheets write several runs into one file."""
    with pytest.raises(ValueError, match="only stacked and sheets hold several"):
        render(preview[:2], Layout.TIDY)
