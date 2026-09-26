"""Contract tests for the mechanistic Pichia (Komagataella phaffii) methanol family."""

from __future__ import annotations

import time

import pytest

from scripts.synth_data.models import RunRecipe
from scripts.synth_data.organisms.pichia_methanol import (
    ASSAY_METRICS,
    DEFAULTS,
    OFFLINE_METRICS,
    PROCESS_METRICS,
    simulate_clean,
)

PROGRAM_510 = dict(
    name="pichia_test",
    model_key="pichia_methanol",
    program="FP-KOM-510",
    organism="Komagataella phaffii",
    duration_h=120.0,
    dt_h=0.1,
    feed_start_h=12.0,
    induction_h=44.0,
    scale_l=2.0,
)
PROGRAM_512 = {
    **PROGRAM_510,
    "program": "FP-KOM-512",
    "duration_h": 132.0,
    "feed_start_h": 14.0,
    "induction_h": 48.0,
}
PRE_PORT_COLUMNS = [
    "Time (h)",
    "OD 600",
    "Dry Cell Weight (g/L)",
    "Product Concentration (g/L)",
    "DO (%)",
    "Glycerol Delivered (kg)",
    "Methanol Delivered (kg)",
    "Feed Delivered (kg)",
    "CER (mmol/L*hr)",
    "OUR (mmol/L*hr)",
    "Vessel Weight (kg)",
    "pH",
    "Temperature (C)",
    "Agitation (RPM)",
    "Base Weight (kg)",
    "Vessel Volume (L)",
    "Glycerol (g/L)",
    "Methanol (g/L)",
    "Foam Proxy",
    "Productivity (g/L/h)",
    "Yield (%)",
]


def run(seed: int = 42, program: dict | None = None, **overrides):
    """Simulate one Pichia run with the FP-KOM-510 defaults."""
    return simulate_clean(RunRecipe(**(program or PROGRAM_510), seed=seed, **overrides))


@pytest.fixture(scope="module")
def baseline():
    """Return the default FP-KOM-510 simulation."""
    return run()


def test_same_seed_reproduces_every_row_and_signature(baseline):
    repeat = run()
    assert repeat.rows == baseline.rows
    assert repeat.signatures == baseline.signatures
    assert repeat.recorded_conditions == baseline.recorded_conditions


def test_emits_every_pre_port_column_and_grouping(baseline):
    for column in PRE_PORT_COLUMNS:
        assert column in baseline.rows[0], column
    grouped = {metric for group in baseline.series_groups for metric in group["metrics"]}
    assert set(OFFLINE_METRICS + PROCESS_METRICS + ASSAY_METRICS) == grouped
    assert grouped.issubset(set(baseline.rows[0]))


def test_every_emitted_column_is_non_negative_and_finite(baseline):
    for row in baseline.rows:
        for column, value in row.items():
            assert value == value, column  # not NaN
            if column in {"Specific Growth Rate (1/h)"}:
                continue
            assert value >= -1e-9, (column, row["Time (h)"], value)


def test_planned_and_recorded_cover_every_default_key(baseline):
    for key in DEFAULTS:
        assert key in baseline.planned_conditions, key
        assert key in baseline.recorded_conditions, key
    assert baseline.recorded_conditions["clone"] == "parent"
    assert baseline.recorded_conditions["medium"] == "M1"
    # Recorded values are the achieved ones, close to but not identical with the planned ones.
    assert 29.0 < baseline.recorded_conditions["temperature_c"] < 31.0
    assert 24.0 < baseline.recorded_conditions["production_temperature_c"] < 26.0
    assert 1.8 <= baseline.recorded_conditions["methanol_setpoint_g_l"] <= 2.2
    assert 1.1 <= baseline.recorded_conditions["feed_rate_g_l_h"] <= 1.5
    assert 1.9 <= baseline.recorded_conditions["inoculum_density"] <= 2.5


def test_carbon_and_volume_balances_close(baseline):
    assert baseline.balance["carbon_closure_fraction"] <= 0.03
    assert baseline.balance["clean_trajectory_carbon_audit"]["closure_fraction"] <= 0.03
    assert baseline.balance["volume_closure_l"] < 1e-4


def test_signatures_sit_in_their_literature_bands(baseline):
    signatures = baseline.signatures
    assert 2.5 <= signatures["doubling_time_h"] <= 4.0
    assert signatures["exponential_phase_r2"] >= 0.99
    assert 0.5 <= signatures["lag_h"] <= 3.0
    # The glycerol batch ends just before the scheduled feed start.
    assert 9.0 <= signatures["glycerol_depletion_h"] <= 12.5
    assert 1.5 <= signatures["methanol_adaptation_h"] <= 6.0
    assert 0.60 <= signatures["rq_mean_glycerol"] <= 0.90
    assert 0.45 <= signatures["rq_mean_methanol"] <= 0.70
    assert signatures["rq_mean_methanol"] < signatures["rq_mean_glycerol"]
    assert signatures["product_at_induction_g_per_L"] < 0.01
    assert 60.0 <= signatures["peak_our_mmol_per_l_h"] <= 260.0
    assert 0.5 <= signatures["max_co2_offgas_percent"] <= 5.0
    assert 40.0 <= signatures["max_dcw_g_per_L"] <= 120.0
    # The "methanol_induction" schedule: 2 h through the batch, then 4 h day / 6 h night.
    assert 25 <= signatures["sample_count"] <= 40


def test_offline_schedule_covers_the_exponential_phase(baseline):
    low, high = baseline.signatures["exponential_window_h"]
    inside = [t for t in baseline.sample_times_h if low - 1e-9 <= t <= high + 1e-9]
    assert len(inside) >= 4, inside


def test_product_is_zero_until_methanol_and_glycerol_is_gone_at_harvest(baseline):
    methanol_start = baseline.parameters["methanol_start_h"]
    for row in baseline.rows:
        if row["Time (h)"] <= methanol_start:
            assert row["Product Concentration (g/L)"] < 0.01
            assert row["Methanol (g/L)"] < 0.05
    assert baseline.rows[-1]["Glycerol (g/L)"] < 0.5
    assert baseline.rows[-1]["Product Concentration (g/L)"] > 1.0


def test_methanol_setpoint_drives_the_product_optimum():
    titers = {}
    peak_methanol = {}
    for setpoint in (0.5, 1.5, 3.0, 5.0):
        clean = run(methanol_setpoint_g_l=setpoint)
        titers[setpoint] = clean.truth_metrics["final_product_g_per_L"]
        peak_methanol[setpoint] = clean.signatures["max_methanol_g_per_L"]
    assert titers[0.5] < titers[1.5] < titers[3.0]
    assert titers[5.0] < 0.5 * titers[0.5]
    # The toxic level is the only one that breaches the 4 g/L limit the study checks.
    assert peak_methanol[5.0] > 4.0
    assert peak_methanol[3.0] < 4.0
    assert (titers[3.0] - titers[0.5]) / titers[0.5] > 0.15


def test_every_planned_field_changes_the_simulation(baseline):
    variants = {
        "temperature_c": 33.0,
        "production_temperature_c": 30.0,
        "temperature_shift_h": 60.0,
        "methanol_setpoint_g_l": 1.0,
        "feed_rate_g_l_h": 1.8,
        "ph_setpoint": 6.0,
        "do_setpoint_percent": 45.0,
        "inoculum_density": 1.2,
        "clone": "A",
        "medium": "M3",
    }
    assert set(variants) == set(DEFAULTS)
    for field, value in variants.items():
        clean = run(**{field: value})
        assert clean.rows != baseline.rows, field


def test_unknown_clone_and_medium_labels_are_accepted():
    clean = run(clone="XQ-7", medium="M9")
    assert clean.recorded_conditions["clone"] == "XQ-7"
    assert clean.recorded_conditions["medium"] == "M9"
    assert clean.truth_metrics["final_product_g_per_L"] > 0.5


def test_clone_table_orders_titer_and_medium_changes_the_batch():
    titers = {clone: run(clone=clone).truth_metrics["final_product_g_per_L"] for clone in "AF"}
    parent = run().truth_metrics["final_product_g_per_L"]
    assert titers["F"] < parent < titers["A"]
    charges = {
        medium: run(medium=medium).parameters["batch_glycerol_charge_g_per_L"]
        for medium in ("M1", "M2", "M3")
    }
    assert charges["M2"] < charges["M1"] < charges["M3"]


def test_higher_glycerol_feed_rate_builds_more_biomass():
    low = run(feed_rate_g_l_h=0.9).truth_metrics["max_dcw_g_per_L"]
    high = run(feed_rate_g_l_h=1.8).truth_metrics["max_dcw_g_per_L"]
    assert high > low * 1.15


def test_higher_ph_degrades_more_product():
    low = run(ph_setpoint=4.5)
    high = run(ph_setpoint=6.0)
    assert (
        high.truth_metrics["degraded_product_g_per_L"]
        > low.truth_metrics["degraded_product_g_per_L"]
    )
    assert high.truth_metrics["final_product_g_per_L"] < low.truth_metrics["final_product_g_per_L"]


def test_anomaly_profiles(baseline):
    normal = baseline.truth_metrics["final_product_g_per_L"]
    pathology = run(anomaly_profile="pathology")
    assert pathology.rows == baseline.rows
    under = run(anomaly_profile="underperforming").truth_metrics["final_product_g_per_L"]
    assert 0.50 * normal <= under <= 0.75 * normal
    development = run(anomaly_profile="process_development")
    assert development.rows != baseline.rows
    # The deliberate deviation is a late glycerol feed start.
    assert development.parameters["feed_start_h"] > baseline.parameters["feed_start_h"] + 1.0


def test_mut_s_program_is_slower_on_methanol_but_the_same_on_glycerol():
    mut_plus = run()
    mut_s = run(program=PROGRAM_512)
    assert mut_s.parameters["phenotype"] == "MutS"
    assert (
        mut_s.parameters["mu_max_methanol_1_per_h"] < mut_plus.parameters["mu_max_methanol_1_per_h"]
    )
    assert mut_s.signatures["methanol_adaptation_h"] > mut_plus.signatures["methanol_adaptation_h"]
    assert 2.5 <= mut_s.signatures["doubling_time_h"] <= 4.0
    assert (
        mut_s.truth_metrics["final_product_g_per_L"]
        < mut_plus.truth_metrics["final_product_g_per_L"]
    )


def test_replicate_spread_is_between_three_and_ten_percent():
    titers = [run(seed=seed).truth_metrics["final_product_g_per_L"] for seed in range(90, 96)]
    mean = sum(titers) / len(titers)
    variance = sum((value - mean) ** 2 for value in titers) / (len(titers) - 1)
    cv = 100.0 * variance**0.5 / mean
    assert 3.0 <= cv <= 10.0


@pytest.mark.performance
def test_default_recipe_simulates_within_five_seconds():
    started = time.perf_counter()
    run(seed=7)
    assert time.perf_counter() - started < 5.0


def test_cascade_keeps_physical_do_above_five_percent(monkeypatch):
    from scripts.synth_data.organisms import core, pichia_methanol

    original = core.run_reactor
    physical = []

    def capture(recipe, family, config, feeds, **kwargs):
        result = original(recipe, family, config, feeds, **kwargs)
        physical.extend(
            row["DO (%)"] - result.calibration["do_probe_offset_percent"] for row in result.rows
        )
        return result

    monkeypatch.setattr(pichia_methanol, "run_reactor", capture)
    run(seed=7)
    assert min(physical) >= 5.0
