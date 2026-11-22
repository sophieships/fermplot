"""Every layout a generated run is rendered in reads back, under its answer profile, to the run."""

import ast
import operator
import re
import xml.etree.ElementTree as ElementTree
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime

import pytest

from app.core.layout_profile.columns import Elapsed, TimeColumn
from app.core.layout_profile.executor import execute
from app.core.layout_profile.grammar import LayoutProfile
from scripts.synth_data.layouts import WORKBOOK_LAYOUTS, Layout, answers, files, render
from scripts.synth_data.models import SyntheticRunManifest
from scripts.synth_data.run_table import Clock, RunTable, split_unit
from tests.synth_layout_fixtures import PREVIEW_DIR
from tests.synth_layout_fixtures import preview as preview
from tests.workbook_fixtures import MAIN, part

pytestmark = pytest.mark.synth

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


def _expected(run: RunTable, key: Key, *, written: bool = False, vessel: int = 1) -> Readings:
    def when(hours: float) -> float | datetime:
        if key.hours_per_unit is None:
            return run.instant(hours)
        return hours / key.hours_per_unit if written else hours

    expected: Readings = {}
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
        for vessel, answer in enumerate(answers(held, layout), start=1):
            observed = _observed(data, answer.profile, answer.timezone)
            _assert_reads_back(observed, _expected(answer.run, KEYS[layout], vessel=vessel))


LATE_START = RunTable(
    "late-start",
    datetime(2025, 1, 6, 7, 30, tzinfo=UTC),
    (
        Clock(
            "Time (h)",
            ("pH", "DO (%)"),
            (2.0, 4.0, 6.5),
            ((7.0, 40.0), (7.1, 38.5), (6.9, None)),
        ),
        Clock("Sample time (h)", ("Glucose (g/L)",), (3.25, 27.0), ((20.0,), (5.5,))),
    ),
    {},
)
_OPERATORS: dict[type[ast.operator], Callable[[float, float], float]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}
_REFERENCE = re.compile(r"\$?([A-Z]+)\$?([0-9]+)")


@pytest.mark.parametrize("layout", sorted(WORKBOOK_LAYOUTS))
def test_workbook_layout_reads_back_clocks_that_start_after_hour_zero(layout: Layout) -> None:
    """A run whose clocks first sample after its hour zero reads back to its own hours."""
    data = render([LATE_START], layout)
    (answer,) = answers([LATE_START], layout)
    observed = _observed(data, answer.profile, answer.timezone)
    _assert_reads_back(observed, _expected(LATE_START, KEYS[layout]))


def _arithmetic(node: ast.expr) -> float:
    if isinstance(node, ast.Constant) and isinstance(node.value, int | float):
        return float(node.value)
    if isinstance(node, ast.BinOp) and type(node.op) in _OPERATORS:
        return _OPERATORS[type(node.op)](_arithmetic(node.left), _arithmetic(node.right))
    raise AssertionError(f"the formula holds {ast.dump(node)}, which is not arithmetic")


def test_formula_column_computes_the_hours_it_caches() -> None:
    """Each formula, evaluated over the cells it names, gives the value cached for it."""
    sheet = ElementTree.fromstring(
        part(render([LATE_START], Layout.WORKBOOK_FORMULAS), "xl/worksheets/sheet1.xml")
    )
    numbers: dict[str, str] = {}
    formulas: dict[str, tuple[str, float]] = {}
    for cell in sheet.iter(f"{{{MAIN}}}c"):
        reference, stored = cell.get("r", ""), cell.findtext(f"{{{MAIN}}}v", "")
        if cell.get("t") is None:
            numbers[reference] = stored
        formula = cell.findtext(f"{{{MAIN}}}f")
        if formula is not None:
            formulas[reference] = (formula, float(stored))

    assert formulas
    for reference, (text, cached) in formulas.items():
        expression = _REFERENCE.sub(lambda name: numbers[name[1] + name[2]], text)
        computed = _arithmetic(ast.parse(expression, mode="eval").body)
        assert computed == pytest.approx(cached, abs=1e-6), (reference, text)


@pytest.mark.parametrize(
    "layout", [layout for layout, key in KEYS.items() if key.hours_per_unit is not None]
)
def test_elapsed_layout_counts_time_in_its_own_unit(
    preview: list[RunTable], layout: Layout
) -> None:
    """Read as plain hours, the time column holds the run's hours over the unit's hours."""
    for held in files(preview, layout):
        data = render(held, layout)
        for vessel, answer in enumerate(answers(held, layout), start=1):
            observed = _observed(data, _in_hours(answer.profile), answer.timezone)
            expected = _expected(answer.run, KEYS[layout], written=True, vessel=vessel)
            _assert_reads_back(observed, expected)


@pytest.mark.parametrize(
    "layout",
    [Layout.STACKED, Layout.VESSELS_SIDE_BY_SIDE, Layout.VESSEL_BLOCKS, Layout.WORKBOOK_SHEETS],
)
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
    """Only the layouts of several vessels write several runs into one file."""
    with pytest.raises(ValueError, match="holds one run"):
        render(preview[:2], Layout.TIDY)
