"""Contract tests for the Penicillium chrysogenum penicillin family.

These pin the behaviour the alpha corpus and the `penicillin-golden-batch` study rely on:
determinism, the planned/recorded condition contract, carbon closure, the trajectory
signatures and their bands, the direction of each planned-condition effect, and the four
anomaly profiles. Bands come from `handoffs/f1-penicillium.md` in the run's state directory.
"""

from __future__ import annotations

import numpy as np
import pytest

from scripts.synth_data.models import RunRecipe
from scripts.synth_data.organisms.penicillium_penicillin import (
    DEFAULTS,
    broth_viscosity_cp,
    hydrolysis_rate_1_per_h,
    simulate_clean,
)
from scripts.synth_data.organisms.parametric import CleanSimulation

PROGRAM = dict(
    model_key="penicillium_penicillin",
    organism="Penicillium chrysogenum",
    product="penicillin FP-810",
    program="FP-PEN-810",
    scale_l=250.0,
    duration_h=220.0,
    dt_h=0.2,
    feed_start_h=32.0,
    induction_h=72.0,
)
REQUIRED_COLUMNS = [
    "Time (h)",
    "Dry Cell Weight (g/L)",
    "Product Concentration (g/L)",
    "Penicillin (g/L)",
    "DO (%)",
    "Feed Delivered (kg)",
    "Glucose Delivered (kg)",
    "CER (mmol/L*hr)",
    "OUR (mmol/L*hr)",
    "Vessel Weight (kg)",
    "pH",
    "Temperature (C)",
    "Agitation (RPM)",
    "Base Weight (kg)",
    "Vessel Volume (L)",
    "Glucose (g/L)",
    "Lactose (g/L)",
    "Ammonia (mM)",
    "Broth Viscosity (cP)",
    "Productivity (g/L/h)",
    "Yield (%)",
]


def run(seed: int = 508_001, **overrides) -> CleanSimulation:
    """Simulate one FP-PEN-810 run with optional recipe overrides."""
    return simulate_clean(RunRecipe(seed=seed, **{**PROGRAM, **overrides}))


@pytest.fixture(scope="module")
def baseline() -> CleanSimulation:
    """Return the default 250 L platform run."""
    return run()


def test_simulation_is_deterministic(baseline: CleanSimulation) -> None:
    repeat = run()
    assert repeat.signatures == baseline.signatures
    assert repeat.rows[-1] == baseline.rows[-1]
    assert repeat.parameters == baseline.parameters


def test_emits_every_required_column(baseline: CleanSimulation) -> None:
    for column in REQUIRED_COLUMNS:
        assert column in baseline.rows[0], column
    grouped = {metric for group in baseline.series_groups for metric in group["metrics"]}
    assert grouped.issubset(set(baseline.rows[0]))


def test_every_column_is_non_negative_and_finite(baseline: CleanSimulation) -> None:
    for row in baseline.rows:
        for column, value in row.items():
            assert np.isfinite(value), (column, row["Time (h)"])
            if column != "Specific Growth Rate (1/h)":
                assert value >= -1e-9, (column, row["Time (h)"], value)


def test_trajectory_is_dense_over_the_whole_run(baseline: CleanSimulation) -> None:
    times = [row["Time (h)"] for row in baseline.rows]
    assert times[0] == 0.0
    assert times[-1] == pytest.approx(PROGRAM["duration_h"])
    assert len(times) >= int(round(PROGRAM["duration_h"] / (PROGRAM["dt_h"] / 4))) + 1
    assert max(b - a for a, b in zip(times, times[1:])) <= PROGRAM["dt_h"] / 4 + 1e-9


def test_planned_conditions_cover_defaults_and_are_echoed(baseline: CleanSimulation) -> None:
    assert set(baseline.planned_conditions) == set(DEFAULTS) | {"feed_start_h", "induction_h"}
    for key in DEFAULTS:
        assert key in baseline.recorded_conditions, key
    assert baseline.recorded_conditions["clone"] == "parent"
    assert baseline.recorded_conditions["medium"] == "M1"
    assert baseline.recorded_conditions["temperature_c"] == pytest.approx(25.0, abs=0.6)
    assert baseline.recorded_conditions["ph_setpoint"] == pytest.approx(6.5, abs=0.1)
    assert baseline.recorded_conditions["inoculum_density"] == pytest.approx(0.55, rel=0.25)
    assert baseline.recorded_conditions["feed_rate_g_l_h"] == pytest.approx(1.30, rel=0.20)


def test_fields_that_do_not_apply_are_ignored() -> None:
    sim = run(inducer_mm=1.0, methanol_setpoint_g_l=3.0, feed_bolus_percent_per_day=5.0)
    assert "inducer_mm" not in sim.planned_conditions
    assert sim.signatures == run().signatures


def test_carbon_and_volume_balances_close(baseline: CleanSimulation) -> None:
    audit = baseline.balance["clean_trajectory_carbon_audit"]
    assert audit["closure_fraction"] <= 0.03
    assert audit["input_carbon_mol"] > 0.0
    assert baseline.balance["carbon_closure_fraction"] <= 0.03
    assert baseline.balance["volume_closure_l"] <= 1e-3


def test_signature_bands(baseline: CleanSimulation) -> None:
    s = baseline.signatures
    assert 6.0 <= s["doubling_time_h"] <= 10.0
    assert s["exponential_phase_r2"] >= 0.99
    assert 0.5 <= s["lag_h"] <= 5.0
    assert 28.0 <= s["glucose_depletion_h"] <= 50.0
    assert s["penicillin_onset_h"] >= s["glucose_depletion_h"] - 2.0
    assert 18.0 <= s["penicillin_at_harvest_g_per_L"] <= 30.0
    assert 3.0 <= s["hydrolysis_loss_g_per_L"] <= 9.0
    assert 200.0 <= s["max_viscosity_cP"] <= 400.0
    assert 18.0 <= s["max_dcw_g_per_L"] <= 45.0
    assert 1.0 <= s["rq_mean_production"] <= 1.08
    assert s["min_do_percent"] >= 5.0
    assert 0.5 <= s["max_co2_offgas_percent"] <= 5.0
    assert 20.0 <= s["peak_our_mmol_per_l_h"] <= 80.0
    assert 2.0 <= s["lactose_final_g_per_L"] <= 15.0
    assert s["sample_count"] >= 20


def test_biomass_peaks_and_then_autolyses(baseline: CleanSimulation) -> None:
    dcw = [row["Dry Cell Weight (g/L)"] for row in baseline.rows]
    peak = int(np.argmax(dcw))
    assert 60.0 <= baseline.rows[peak]["Time (h)"] <= 180.0
    assert dcw[-1] < dcw[peak] * 0.97, "biomass must turn down after the plateau"


def test_batch_glucose_crashes_rather_than_falling_linearly(baseline: CleanSimulation) -> None:
    rows = baseline.rows
    depletion = baseline.signatures["glucose_depletion_h"]
    before = next(r for r in rows if r["Time (h)"] >= depletion - 12.0)
    at = next(r for r in rows if r["Time (h)"] >= depletion)
    first = rows[0]
    early_slope = (first["Glucose (g/L)"] - before["Glucose (g/L)"]) / (before["Time (h)"] or 1.0)
    crash_slope = (before["Glucose (g/L)"] - at["Glucose (g/L)"]) / 12.0
    assert crash_slope > 2.0 * early_slope
    late = [r["Glucose (g/L)"] for r in rows if r["Time (h)"] > depletion + 20.0]
    assert max(late) < 0.5, "fed-batch residual glucose stays in the repression-free band"


def test_penicillin_starts_after_the_batch_sugar_is_gone(baseline: CleanSimulation) -> None:
    rows = baseline.rows
    depletion = baseline.signatures["glucose_depletion_h"]
    before = [r["Penicillin (g/L)"] for r in rows if r["Time (h)"] < depletion - 5.0]
    assert max(before) < 0.05
    assert rows[-1]["Penicillin (g/L)"] > rows[0]["Penicillin (g/L)"]
    assert rows[-1]["Product Concentration (g/L)"] == rows[-1]["Penicillin (g/L)"]


def test_titer_slope_flattens_as_hydrolysis_catches_up(baseline: CleanSimulation) -> None:
    def slope(start: float, end: float) -> float:
        first = next(r for r in baseline.rows if r["Time (h)"] >= start)
        last = next(r for r in baseline.rows if r["Time (h)"] >= end)
        return (last["Penicillin (g/L)"] - first["Penicillin (g/L)"]) / (end - start)

    assert slope(180.0, 220.0) < 0.8 * slope(90.0, 130.0)


def test_do_dips_below_setpoint_without_sitting_on_the_clamp(baseline: CleanSimulation) -> None:
    do = [r["DO (%)"] for r in baseline.rows if r["Time (h)"] > 5.0]
    assert min(do) < DEFAULTS["do_setpoint_percent"]
    assert min(do) > 5.0
    clamped = sum(1 for value in do if value < 5.0)
    assert clamped == 0


def test_dissolved_oxygen_cascade_steps_agitation_then_air_then_oxygen(
    baseline: CleanSimulation,
) -> None:
    rows = baseline.rows
    agitation = [r["Agitation (RPM)"] for r in rows]
    airflow = [r["Airflow (vvm)"] for r in rows]
    assert max(agitation) > min(agitation)
    assert max(airflow) > min(airflow)
    first_agitation = next(r["Time (h)"] for r in rows if r["Agitation (RPM)"] > agitation[0])
    first_airflow = next(
        (r["Time (h)"] for r in rows if r["Airflow (vvm)"] > airflow[0] + 1e-9),
        None,
    )
    assert first_airflow is not None
    assert first_agitation <= first_airflow


def test_viscosity_rises_with_biomass_and_suppresses_kla(baseline: CleanSimulation) -> None:
    assert broth_viscosity_cp(20.0, 0.8) > broth_viscosity_cp(10.0, 0.8)
    # At identical actuator settings the only thing left to move kLa is the broth.
    grouped: dict[tuple[float, float], list[tuple[float, float]]] = {}
    for row in baseline.rows:
        key = (row["Agitation (RPM)"], round(row["Airflow (vvm)"], 2))
        grouped.setdefault(key, []).append((row["Broth Viscosity (cP)"], row["kLa (1/h)"]))
    pairs = max(grouped.values(), key=len)
    thin = min(pairs)
    thick = max(pairs)
    assert thick[0] > 1.3 * thin[0], "need a wide viscosity span at one actuator setting"
    assert thick[1] < thin[1], "kLa must fall as the broth thickens"


def test_base_weight_and_feed_are_monotonic(baseline: CleanSimulation) -> None:
    for column in ("Base Weight (kg)", "Feed Delivered (kg)", "Glucose Delivered (kg)"):
        values = [row[column] for row in baseline.rows]
        assert all(b >= a - 1e-9 for a, b in zip(values, values[1:])), column
    assert baseline.rows[-1]["Base Weight (kg)"] > 0.0


def test_no_feed_before_the_programmed_feed_start(baseline: CleanSimulation) -> None:
    before = [r for r in baseline.rows if r["Time (h)"] < PROGRAM["feed_start_h"] - 2.0]
    assert max(r["Glucose Delivered (kg)"] for r in before) == 0.0


def test_hydrolysis_rate_matches_the_indpensim_rate_law() -> None:
    assert hydrolysis_rate_1_per_h(6.5, 24.85) == pytest.approx(0.0026, abs=0.0003)
    assert hydrolysis_rate_1_per_h(6.5, 28.0) > hydrolysis_rate_1_per_h(6.5, 22.0)


@pytest.mark.parametrize(
    ("field", "low", "high", "signature", "direction"),
    [
        ("feed_rate_g_l_h", 1.0, 1.6, "max_dcw_g_per_L", 1),
        ("feed_rate_g_l_h", 1.0, 1.6, "max_viscosity_cP", 1),
        ("temperature_c", 22.0, 28.0, "doubling_time_h", -1),
        ("inoculum_density", 0.3, 0.9, "glucose_depletion_h", -1),
        ("do_setpoint_percent", 20.0, 45.0, "min_do_percent_late", 1),
        ("ph_setpoint", 6.5, 6.0, "penicillin_at_harvest_g_per_L", -1),
    ],
)
def test_planned_field_moves_the_simulation(
    field: str, low: float, high: float, signature: str, direction: int
) -> None:
    low_value = run(**{field: low}).signatures[signature]
    high_value = run(**{field: high}).signatures[signature]
    assert direction * (high_value - low_value) > 0, (field, signature, low_value, high_value)


@pytest.mark.parametrize("clone", ["parent", "A", "B", "C", "D", "E", "F", "unknown-label"])
def test_every_clone_label_is_accepted(clone: str) -> None:
    sim = run(clone=clone)
    assert sim.recorded_conditions["clone"] == clone
    assert sim.signatures["penicillin_at_harvest_g_per_L"] > 5.0


@pytest.mark.parametrize("medium", ["M1", "M2", "M3", "unknown-lot"])
def test_every_medium_label_is_accepted(medium: str) -> None:
    sim = run(medium=medium)
    assert sim.recorded_conditions["medium"] == medium
    assert sim.signatures["penicillin_at_harvest_g_per_L"] > 5.0


def test_clone_qp_ordering_follows_the_clone_table() -> None:
    high = run(clone="A").signatures["penicillin_at_harvest_g_per_L"]
    low = run(clone="F").signatures["penicillin_at_harvest_g_per_L"]
    assert high > low


def test_underperforming_loses_titer_through_a_physical_cause() -> None:
    normal = [run(seed=508_020 + i) for i in range(1, 4)]
    poor = [run(seed=508_020 + i, anomaly_profile="underperforming") for i in range(1, 4)]
    normal_titer = np.mean([s.signatures["penicillin_at_harvest_g_per_L"] for s in normal])
    poor_titer = np.mean([s.signatures["penicillin_at_harvest_g_per_L"] for s in poor])
    assert 0.45 <= poor_titer / normal_titer <= 0.75
    assert poor_titer < 18.0, "underperforming runs land below the declared range"
    # The cause is visible: less biomass carried through the idiophase, so a thinner broth.
    assert np.mean([s.signatures["max_dcw_g_per_L"] for s in poor]) < np.mean(
        [s.signatures["max_dcw_g_per_L"] for s in normal]
    )
    assert np.mean([s.signatures["max_viscosity_cP"] for s in poor]) < np.mean(
        [s.signatures["max_viscosity_cP"] for s in normal]
    )
    # ... and not a scalar on the output: growth and the batch phase are untouched.
    for sim in poor:
        assert 6.0 <= sim.signatures["doubling_time_h"] <= 10.0


def test_process_development_widens_the_spread_and_starts_the_feed_late() -> None:
    seeds = range(508_021, 508_027)
    normal = np.array([run(seed=s).signatures["penicillin_at_harvest_g_per_L"] for s in seeds])
    varied = np.array(
        [
            run(seed=s, anomaly_profile="process_development").signatures[
                "penicillin_at_harvest_g_per_L"
            ]
            for s in seeds
        ]
    )
    assert varied.std(ddof=1) > normal.std(ddof=1)
    assert (
        run(seed=508_001, anomaly_profile="process_development").parameters["feed_start_h"]
        > run(seed=508_001).parameters["feed_start_h"] + 4.0
    )


def test_pathology_profile_keeps_the_normal_trajectory() -> None:
    assert run(anomaly_profile="pathology").signatures == run().signatures


@pytest.mark.parametrize(
    "profile", ["normal", "process_development", "underperforming", "pathology"]
)
def test_every_anomaly_profile_stays_physical(profile: str) -> None:
    sim = run(anomaly_profile=profile)
    assert sim.balance["clean_trajectory_carbon_audit"]["closure_fraction"] <= 0.03
    assert min(r["Dry Cell Weight (g/L)"] for r in sim.rows) >= 0.0
    assert sim.rows[-1]["Penicillin (g/L)"] > 1.0
    assert sim.signatures["max_viscosity_cP"] <= 400.0


def test_short_two_litre_smoke_recipe_still_runs() -> None:
    sim = simulate_clean(
        RunRecipe(
            name="penicillium_penicillin_smoke",
            seed=91,
            model_key="penicillium_penicillin",
            organism="Penicillium chrysogenum",
            product="demo product",
            duration_h=48.0,
            dt_h=0.2,
            feed_start_h=8.0,
            induction_h=18.0,
        )
    )
    assert sim.truth_metrics["max_viscosity_cP"] > 0.0
    assert [phase.phase_type for phase in sim.phases] == ["batch", "feed", "production"]


def test_program_820_variant_stays_in_band() -> None:
    sim = run(
        duration_h=196.0,
        feed_start_h=30.0,
        induction_h=68.0,
        program="FP-PEN-820",
        organism="Penicillium rubens",
    )
    assert 15.0 <= sim.signatures["penicillin_at_harvest_g_per_L"] <= 30.0
    assert sim.balance["clean_trajectory_carbon_audit"]["closure_fraction"] <= 0.03


def test_phases_and_events_cover_the_run(baseline: CleanSimulation) -> None:
    assert [phase.phase_type for phase in baseline.phases] == ["batch", "feed", "production"]
    for earlier, later in zip(baseline.phases, baseline.phases[1:]):
        assert earlier.end_time_hours == later.start_time_hours
        assert later.end_time_hours > later.start_time_hours
    types = {event.event_type for event in baseline.events}
    assert {"inoculation", "feed_start", "production_start", "harvest"} <= types
    for event in baseline.events:
        assert 0.0 <= event.time_hours <= PROGRAM["duration_h"]


def test_assay_plan_defers_product_columns(baseline: CleanSimulation) -> None:
    for column in ("Penicillin (g/L)", "Product Concentration (g/L)", "Productivity (g/L/h)"):
        assert baseline.assay_plan[column]["from_h"] == PROGRAM["feed_start_h"]
