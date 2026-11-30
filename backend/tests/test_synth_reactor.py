"""Physical vessel and probe contracts for the shared reactor."""

from dataclasses import replace
from itertools import pairwise
from typing import ClassVar

import numpy as np
import pytest

from scripts.synth_data.models import RunRecipe
from scripts.synth_data.organisms import core

pytestmark = pytest.mark.synth


class InertFamily:
    product_compound = "protein"
    biomass_g_per_unit = 1.0
    biomass_amount_unit = "g"
    dead_species = "biomass"
    hidden_species: ClassVar[set[str]] = set()
    species_compounds: ClassVar[dict[str, str]] = {}

    def __init__(self, *, bolus=0.0, feed=0.0):
        self.bolus = bolus
        self.feed = feed

    def boluses(self, state, ctx):
        return {"feed": self.bolus} if state.time_h == 0.0 else {}

    def feeds(self, state, ctx):
        return {"feed": self.feed}

    def rates(self, state, ctx):
        return core.Rates()

    def temperature_setpoint(self, time_h, ctx):
        return 30.0

    def columns(self, state, rates, ctx):
        return {"true_do": state.do_percent, "true_ph": state.ph, "true_temp": state.temp_c}


def run_inert(monkeypatch, *, family=None, samples=None, **overrides):
    monkeypatch.setattr(core, "sample_schedule", lambda *a, **k: samples or [0.0])
    planned = {"temperature_c": 30.0, "ph_setpoint": 7.0, "do_setpoint_percent": 30.0}
    config = core.microbial_reactor_config(2.0, planned)
    config = replace(config, **overrides)
    return core.run_reactor(
        RunRecipe(duration_h=1.0, dt_h=0.25),
        family or InertFamily(),
        config,
        {"feed": core.FeedSolution("feed", {"glucose": 10.0})},
        planned=planned,
        rng=np.random.default_rng(7),
        initial_species={"glucose": 10.0},
        initial_biomass=1.0,
        initial_custom={},
        lag_h=1.0,
        sampling_profile="microbial",
        batch_end_h=0.0,
    )


@pytest.mark.parametrize(("controller_u", "rpm"), [(0.0, 175.0), (0.25, 265.0), (0.8, 350.0)])
def test_cascade_agitation_stays_within_a_range_that_is_not_whole_steps(controller_u, rpm):
    planned = {"temperature_c": 37.0, "ph_setpoint": 7.0, "do_setpoint_percent": 40.0}
    config = core.microbial_reactor_config(
        20.0,
        planned,
        kla_max_1_per_h=100.0,
        agitation_min_rpm=175.0,
        agitation_max_rpm=350.0,
        agitation_step_rpm=10.0,
    )
    state = core.State(0.0, 1.0, {}, 0.0, 12.0, 40.0, 37.0, 37.0, 7.0, controller_u=controller_u)
    core._apply_cascade(config, state)
    assert state.agitation_rpm == rpm
    if controller_u == 0.8:
        assert core._kla(config, state, 1.0) == pytest.approx(100.0)


@pytest.mark.parametrize("initial", [0.0, -1.0, 2.01])
def test_reactor_rejects_invalid_initial_volume(monkeypatch, initial):
    with pytest.raises(ValueError, match="Initial working volume"):
        run_inert(monkeypatch, initial_volume_l=initial)


@pytest.mark.parametrize("family", [InertFamily(bolus=0.01), InertFamily(feed=0.01)])
def test_reactor_rejects_transient_overflow_before_evaporation(monkeypatch, family):
    with pytest.raises(ValueError, match="within vessel capacity"):
        run_inert(monkeypatch, family=family, initial_volume_l=2.0, evaporation_fraction_per_h=0.1)


def test_reactor_evaporation_preserves_solute_and_balances(monkeypatch):
    result = run_inert(monkeypatch, evaporation_fraction_per_h=0.01)
    assert result.state.v == pytest.approx(1.2 - result.state.evaporated_l)
    assert result.state.species["glucose"] * result.state.v == pytest.approx(12.0)
    assert result.state.x * result.state.v == pytest.approx(
        1.2 * result.calibration["inoculum_factor"]
    )
    assert result.balance["volume_closure_l"] == 0.0
    assert result.balance["carbon_closure_fraction"] == 0.0
    assert result.balance["maximum_working_volume_l"] == 1.2


def test_reactor_probe_reading_is_true_plus_signed_offset(monkeypatch):
    result = run_inert(monkeypatch)
    for column, physical, offset in (
        ("DO (%)", "true_do", "do_probe_offset_percent"),
        ("pH", "true_ph", "ph_probe_offset"),
        ("Temperature (C)", "true_temp", "temperature_offset_c"),
    ):
        for row in result.rows:
            assert row[column] - row[physical] == pytest.approx(result.calibration[offset])
    assert result.rows[-1]["Temperature (C)"] == pytest.approx(30.0, abs=0.003)
    assert result.recorded["temperature_c"] == round(
        float(np.mean([row["Temperature (C)"] for row in result.rows])), 2
    )


def test_reactor_sample_ledger_includes_harvest_without_do_spike(monkeypatch):
    result = run_inert(monkeypatch, samples=[0.0, 0.5, 1.0])
    assert result.rows[-1]["Sampled Volume (L)"] == pytest.approx(0.016)
    assert result.state.sample_count == 2
    assert result.balance["volume_closure_l"] == 0.0
    assert result.balance["carbon_closure_fraction"] == 0.0
    for row in result.rows:
        assert row["DO (%)"] - row["true_do"] == pytest.approx(
            result.calibration["do_probe_offset_percent"]
        )


def test_cho_bolus_uses_fixed_feed_start_volume_and_glucose_target():
    from scripts.synth_data.organisms.cho_fed_batch import (
        DEFAULTS,
        FEED,
        GLUCOSE_SETPOINT_G_PER_L,
        GLUCOSE_SHOT,
        ChoFamily,
    )

    planned = {**DEFAULTS, "feed_bolus_percent_per_day": 7.0}
    family = ChoFamily(planned, 0.03, 20.0, 1.0, 72.0)
    state = core.State(72.0, 1.0, {"glucose": 0.5}, 0.0, 1.2, 50.0, 36.5, 36.5, 7.0)
    # A 14-day run, so neither bolus falls in the no-feed window before harvest.
    recipe = RunRecipe(duration_h=336.0)
    ctx = core.Context(recipe, planned, {"feed_pump_factor": 1.0}, 0.01, 1.0, 1.0)
    first = family.boluses(state, ctx)
    state.time_h = 96.0
    state.v = 1.5
    second = family.boluses(state, ctx)
    assert first[FEED.name] == second[FEED.name] == pytest.approx(0.084)
    assert state.custom["bolus_percent_total"] == 14.0
    glucose_mass = (
        state.species["glucose"] * state.v
        + second[FEED.name] * FEED.composition["glucose"]
        + second[GLUCOSE_SHOT.name] * GLUCOSE_SHOT.composition["glucose"]
    )
    assert glucose_mass / (state.v + sum(second.values())) == pytest.approx(
        GLUCOSE_SETPOINT_G_PER_L
    )


def test_sample_volume_ledger_survives_sensor_and_csv(tmp_path):
    import csv

    from app.db.seeds.metrics import BIOPROCESS_METRICS
    from scripts.synth_data.csv_writer import write_csv
    from scripts.synth_data.models import SeriesGroup
    from scripts.synth_data.sensors import sample_online

    metric = "Sampled Volume (L)"
    rows = [{"Time (h)": i * 0.25, metric: i * 0.05} for i in range(4)]
    series = sample_online(rows, metric, seed=7, scale_l=2000.0)
    assert [point.value for point in series] == [0.0, 0.05, 0.1, 0.15]
    path = tmp_path / "ledger.csv"
    group = SeriesGroup(
        name="process",
        time_column="Time (h)",
        metrics=[metric],
        interval_h=0.25,
        noise_fraction=0.0,
    )
    write_csv(path, {metric: series}, [group])
    with path.open() as handle:
        assert [float(row[metric]) for row in csv.DictReader(handle)] == [0.0, 0.05, 0.1, 0.15]
    definition = next(m for m in BIOPROCESS_METRICS if m["code"] == "sampled_volume")
    assert metric in definition["alternative_names"]


def test_online_accuracy_and_drift_are_bounded_and_deterministic(monkeypatch):
    from scripts.synth_data import sensors

    metric = "test probe"
    monkeypatch.setitem(
        sensors.ONLINE_SPECS, metric, sensors.OnlineSpec(accuracy_abs=0.2, drift_abs=0.1)
    )
    rows = [{"Time (h)": i * 0.25, metric: 10.0} for i in range(1001)]
    first = sensors.sample_online(rows, metric, seed=7, scale_l=2.0)
    assert first == sensors.sample_online(rows, metric, seed=7, scale_l=2.0)
    accuracy = first[0].value - 10.0
    assert abs(accuracy) <= 0.2
    assert max(abs(point.value - 10.0 - accuracy) for point in first) <= 0.100001
    changes = {round(b.value - a.value, 6) for a, b in pairwise(first)}
    assert len(changes) > 100


def _longest_do_excursion_h(rows, above_percent: float) -> float:
    longest, start = 0.0, None
    for row in rows:
        if row["Time (h)"] < 1.0 or row["DO (%)"] <= above_percent:
            start = None
            continue
        start = row["Time (h)"] if start is None else start
        longest = max(longest, row["Time (h)"] - start)
    return longest


@pytest.mark.parametrize(
    ("model_key", "seed", "overrides"),
    [
        (
            "ecoli_recombinant",
            1001,
            {"program": "FP-ECP-101", "duration_h": 12.0, "dt_h": 0.05, "scale_l": 250.0},
        ),
        (
            "pichia_methanol",
            42,
            {"program": "FP-KOM-510", "duration_h": 48.0, "dt_h": 0.1, "feed_start_h": 12.0},
        ),
    ],
)
def test_enriched_do_spike_at_substrate_exhaustion_ends_within_fifteen_minutes(
    model_key, seed, overrides
):
    from scripts.synth_data.organisms.registry import get_simulator

    recipe = RunRecipe(model_key=model_key, seed=seed, **overrides)
    rows = get_simulator(model_key)(recipe).rows
    assert max(row["Inlet O2 Fraction"] for row in rows) > 0.28
    assert _longest_do_excursion_h(rows, above_percent=105.0) < 0.25


def test_cho_bolus_due_exactly_half_an_interval_before_harvest_goes_in():
    from scripts.synth_data.organisms.cho_fed_batch import DEFAULTS, FEED, ChoFamily

    # 116.2 h is exactly 12 h before a 128.2 h harvest, but 128.2 - 24 / 2 rounds to
    # 116.19999999999999 in floating point.
    family = ChoFamily(DEFAULTS, 0.03, 20.0, 1.0, 92.2)
    state = core.State(92.2, 1.0, {"glucose": 0.5}, 0.0, 1.2, 50.0, 36.5, 36.5, 7.0)
    ctx = core.Context(
        RunRecipe(duration_h=128.2), DEFAULTS, {"feed_pump_factor": 1.0}, 0.01, 1.0, 1.0
    )
    first = family.boluses(state, ctx)
    state.time_h = 116.2
    second = family.boluses(state, ctx)
    assert FEED.name in first
    assert FEED.name in second
