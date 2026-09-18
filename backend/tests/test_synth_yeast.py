"""Contract tests for the mechanistic *S. cerevisiae* ethanol family.

The bands asserted here are the ones recorded in the lane handoff
(`~/.local/state/fermplot-alpha-corpus-20260911/handoffs/f1-yeast.md`); they are deliberately
wider than the tuned centre so a reviewer can see which way a regression moved.
"""

from __future__ import annotations

import math
import statistics

import pytest

from scripts.synth_data.models import RunRecipe
from scripts.synth_data.organisms.parametric import CleanSimulation
from scripts.synth_data.organisms.yeast_ethanol import (
    ASSAY_METRICS,
    CLONES,
    DEFAULTS,
    MEDIA,
    OFFLINE_METRICS,
    PROCESS_METRICS,
    simulate_clean,
)

PROGRAM_610 = {
    "model_key": "yeast_ethanol",
    "program": "FP-YEA-610",
    "organism": "Saccharomyces cerevisiae",
    "product": "ethanol FP-610",
    "duration_h": 48.0,
    "dt_h": 0.05,
    "feed_start_h": 8.0,
    "induction_h": 8.0,
}
BASE_SEED = 504_001


def run(seed: int = BASE_SEED, **overrides: object) -> CleanSimulation:
    """Simulate one FP-YEA-610 run."""
    return simulate_clean(RunRecipe(name="yeast_test", seed=seed, **PROGRAM_610, **overrides))


@pytest.fixture(scope="module")
def baseline() -> CleanSimulation:
    return run()


def test_simulation_is_deterministic_for_a_seed(baseline: CleanSimulation) -> None:
    repeat = run()
    assert repeat.rows == baseline.rows
    assert repeat.signatures == baseline.signatures
    assert repeat.balance == baseline.balance


def test_emits_every_pre_port_column_with_the_same_headers(baseline: CleanSimulation) -> None:
    expected = {
        "Time (h)",
        "Dry Cell Weight (g/L)",
        "Product Concentration (g/L)",
        "DO (%)",
        "Glucose Delivered (kg)",
        "Feed Delivered (kg)",
        "CER (mmol/L*hr)",
        "OUR (mmol/L*hr)",
        "Vessel Weight (kg)",
        "pH",
        "Temperature (C)",
        "Agitation (RPM)",
        "Base Weight (kg)",
        "Vessel Volume (L)",
        "Glucose (g/L)",
        "Ethanol (g/L)",
        "Glycerol (g/L)",
        "Viability (%)",
        "Productivity (g/L/h)",
        "Yield (%)",
        "OD 600",
    }
    assert expected <= set(baseline.rows[0])
    grouped = {metric for group in baseline.series_groups for metric in group["metrics"]}
    assert grouped <= set(baseline.rows[0])
    assert set(OFFLINE_METRICS + PROCESS_METRICS + ASSAY_METRICS) == grouped


def test_dense_trajectory_covers_the_whole_run(baseline: CleanSimulation) -> None:
    assert baseline.rows[0]["Time (h)"] == 0.0
    assert baseline.rows[-1]["Time (h)"] == pytest.approx(48.0)
    assert len(baseline.rows) >= int(round(48.0 / (0.05 / 4))) + 1
    assert (
        max(b["Time (h)"] - a["Time (h)"] for a, b in zip(baseline.rows, baseline.rows[1:]))
        <= 0.05 / 4 + 1e-9
    )


def test_every_emitted_value_is_finite_and_physical(baseline: CleanSimulation) -> None:
    for row in baseline.rows:
        for metric, value in row.items():
            assert math.isfinite(value), f"{metric} is not finite at {row['Time (h)']} h"
            if metric in {"Time (h)", "Temperature (C)", "pH"}:
                continue
            assert value >= 0.0, f"{metric} went negative at {row['Time (h)']} h"
        assert 0.0 <= row["DO (%)"] <= 130.0
        assert 0.0 <= row["Viability (%)"] <= 100.0
        assert 25.0 <= row["Temperature (C)"] <= 40.0
        assert 3.5 <= row["pH"] <= 6.5


def test_planned_conditions_cover_the_contract_fields_and_are_all_recorded(
    baseline: CleanSimulation,
) -> None:
    assert set(baseline.planned_conditions) == set(DEFAULTS) | {"feed_start_h", "induction_h"}
    assert set(baseline.recorded_conditions) == set(DEFAULTS) | {
        "feed_start_h",
        "production_start_h",
    }
    assert baseline.recorded_conditions["clone"] == "parent"
    assert baseline.recorded_conditions["medium"] == "M1"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("temperature_c", 35.0),
        ("feed_rate_g_l_h", 4.0),
        ("ph_setpoint", 5.6),
        ("do_setpoint_percent", 40.0),
        ("inoculum_density", 0.15),
        ("clone", "D"),
        ("medium", "M3"),
    ],
)
def test_every_planned_field_changes_the_simulation(
    baseline: CleanSimulation, field: str, value: object
) -> None:
    changed = run(**{field: value})
    assert changed.planned_conditions[field] == value
    assert changed.rows != baseline.rows


@pytest.mark.parametrize(
    ("field", "planned", "tolerance"),
    [
        ("temperature_c", 34.0, 0.4),
        ("ph_setpoint", 4.6, 0.1),
        ("do_setpoint_percent", 30.0, 4.0),
        ("feed_rate_g_l_h", 6.5, 0.45),
        ("inoculum_density", 0.32, 0.04),
    ],
)
def test_recorded_conditions_track_the_planned_values(
    field: str, planned: float, tolerance: float
) -> None:
    sim = run(**{field: planned})
    assert sim.recorded_conditions[field] == pytest.approx(planned, abs=tolerance)


def test_unknown_categorical_labels_are_accepted(baseline: CleanSimulation) -> None:
    sim = run(clone="Z9", medium="ML-2501")
    assert sim.recorded_conditions["clone"] == "Z9"
    assert sim.recorded_conditions["medium"] == "ML-2501"
    assert sim.truth_metrics["final_ethanol_g_per_L"] > 20.0
    assert sim.rows != baseline.rows


def test_carbon_and_volume_balances_close(baseline: CleanSimulation) -> None:
    audit = baseline.balance["clean_trajectory_carbon_audit"]
    assert audit["closure_fraction"] <= 0.03
    assert baseline.balance["carbon_closure_fraction"] <= 0.03
    assert baseline.balance["volume_closure_l"] <= 1e-4
    assert audit["input_carbon_mol"] > 0.0
    assert audit["offgas_co2_carbon_mol"] > 0.0


def test_signature_bands_for_the_default_recipe(baseline: CleanSimulation) -> None:
    s = baseline.signatures
    assert 1.3 <= s["doubling_time_h"] <= 2.5
    assert s["exponential_phase_r2"] >= 0.99
    assert 0.7 <= s["lag_h"] <= 2.6
    assert 0.0 < s["crabtree_onset_h"] <= 6.0
    assert 55.0 <= s["peak_ethanol_g_per_L"] <= 80.0
    assert 2.5 <= s["glycerol_final_g_per_L"] <= 8.0
    assert 0.33 <= s["ethanol_yield_g_per_g"] <= 0.48
    assert 2.5 <= s["rq_mean_fermentative"] <= 8.0
    assert s["rq_max"] <= 9.0
    assert s["min_do_percent"] > 0.4  # the cascade holds DO off the core's floor
    assert 0.4 <= s["max_co2_offgas_percent"] <= 6.0
    assert 75.0 <= s["final_viability_percent"] <= 97.0
    assert s["sample_count"] >= 18


def test_growth_is_exponential_then_stops_for_a_reason_in_the_data(
    baseline: CleanSimulation,
) -> None:
    rows = baseline.rows
    peak_index = max(range(len(rows)), key=lambda i: rows[i]["Dry Cell Weight (g/L)"])
    # Nitrogen, not the clock, is what ends growth: it is essentially gone at the biomass peak.
    assert rows[peak_index]["Total Nitrogen (g/L)"] < 0.1 * rows[0]["Total Nitrogen (g/L)"]
    assert rows[peak_index]["Ethanol (g/L)"] > 20.0
    assert rows[peak_index]["Dry Cell Weight (g/L)"] > 12.0 * rows[0]["Dry Cell Weight (g/L)"]


def test_crabtree_overflow_starts_while_glucose_is_still_high(baseline: CleanSimulation) -> None:
    rows = baseline.rows
    onset = next(r for r in rows if r["Ethanol (g/L)"] >= 1.0)
    assert onset["Glucose (g/L)"] > 0.5 * rows[0]["Glucose (g/L)"]
    for previous, current in zip(rows, rows[1:]):
        if current["Sampled Carbon (mol)"] != previous["Sampled Carbon (mol)"]:
            continue
        columns = ["Glycerol (g/L)"]
        if min(previous["Glucose (g/L)"], current["Glucose (g/L)"]) > 5.0:
            columns.append("Ethanol (g/L)")
        # Feed and base dilute products without consuming them; samples remove inventory.
        for column in columns:
            before = previous[column] * previous["Vessel Volume (L)"]
            after = current[column] * current["Vessel Volume (L)"]
            # Six-decimal rounding of both factors bounds each product's error.
            roundoff_g = (
                0.5e-6
                * sum(
                    row[field]
                    for row in (previous, current)
                    for field in (column, "Vessel Volume (L)")
                )
                + 0.5e-12
            )
            assert after >= before - roundoff_g


def test_respiratory_quotient_is_high_on_glucose_and_low_on_ethanol(
    baseline: CleanSimulation,
) -> None:
    rows = baseline.rows
    depletion = baseline.signatures["glucose_depletion_h"]
    assert depletion is not None
    fermenting = [
        r["CER (mmol/L*hr)"] / r["OUR (mmol/L*hr)"]
        for r in rows
        if 4.0 <= r["Time (h)"] <= depletion - 4.0 and r["OUR (mmol/L*hr)"] > 2.0
    ]
    assert min(fermenting) > 1.5
    assert statistics.fmean(fermenting) > 2.5
    diauxic = [
        r["CER (mmol/L*hr)"] / r["OUR (mmol/L*hr)"]
        for r in rows
        if r["Time (h)"] >= depletion + 3.0 and r["OUR (mmol/L*hr)"] > 2.0
    ]
    assert diauxic and max(diauxic) < 1.0


def test_glucose_is_not_linear_in_time(baseline: CleanSimulation) -> None:
    rows = [r for r in baseline.rows if r["Time (h)"] <= baseline.signatures["glucose_depletion_h"]]
    times = [r["Time (h)"] for r in rows]
    glucose = [r["Glucose (g/L)"] for r in rows]
    slope = (glucose[-1] - glucose[0]) / (times[-1] - times[0])
    worst = max(abs(g - (glucose[0] + slope * t)) for t, g in zip(times, glucose))
    assert worst > 0.15 * glucose[0]


def test_dissolved_oxygen_moves_and_the_cascade_steps(baseline: CleanSimulation) -> None:
    rows = baseline.rows
    speeds = {r["Agitation (RPM)"] for r in rows}
    assert len(speeds) >= 4
    airflows = {round(r["Airflow (vvm)"], 2) for r in rows}
    assert len(airflows) >= 3
    tail = [r["DO (%)"] for r in rows if r["Time (h)"] > 2.0]
    assert max(tail) - min(tail) > 20.0
    # Base is dosed as a rising staircase and never runs backwards.
    base = [r["Base Weight (kg)"] for r in rows]
    assert base[-1] > 0.005
    assert all(b >= a - 1e-12 for a, b in zip(base, base[1:]))


@pytest.mark.parametrize("clone", sorted(CLONES))
def test_every_clone_produces_a_plausible_run(clone: str) -> None:
    sim = run(clone=clone)
    assert 40.0 <= sim.signatures["peak_ethanol_g_per_L"] <= 85.0
    assert 1.0 <= sim.signatures["glycerol_final_g_per_L"] <= 9.0
    assert sim.balance["clean_trajectory_carbon_audit"]["closure_fraction"] <= 0.03


def test_clone_panel_spreads_the_study_responses() -> None:
    ethanol = {clone: run(clone=clone).truth_metrics["final_ethanol_g_per_L"] for clone in CLONES}
    glycerol = {clone: run(clone=clone).signatures["glycerol_final_g_per_L"] for clone in CLONES}
    spread = (max(ethanol.values()) - min(ethanol.values())) / max(ethanol.values())
    assert 0.15 <= spread <= 0.40
    # The designed direction of the panel: A wins on ethanol, B is the low-glycerol clone,
    # C matches the parent, D and F trail, E spills redox into glycerol.
    assert ethanol["A"] == max(ethanol.values())
    assert min(ethanol["D"], ethanol["F"]) < 0.9 * ethanol["parent"]
    assert ethanol["C"] == pytest.approx(ethanol["parent"], rel=0.03)
    assert glycerol["B"] < glycerol["A"] < glycerol["parent"] < glycerol["E"]
    assert max(glycerol.values()) > 2.5 * min(glycerol.values())


@pytest.mark.parametrize("medium", sorted(MEDIA))
def test_media_change_the_sugar_and_nitrogen_charge(medium: str) -> None:
    sim = run(medium=medium)
    assert sim.rows[0]["Glucose (g/L)"] == pytest.approx(MEDIA[medium][0])
    assert sim.rows[0]["Total Nitrogen (g/L)"] > 0.3
    assert sim.truth_metrics["max_dcw_g_per_L"] > 5.0


def test_higher_feed_rate_delivers_more_sugar_and_more_ethanol() -> None:
    low = run(feed_rate_g_l_h=4.0)
    high = run(feed_rate_g_l_h=5.7)
    assert high.rows[-1]["Glucose Delivered (kg)"] > 1.2 * low.rows[-1]["Glucose Delivered (kg)"]
    assert high.truth_metrics["final_ethanol_g_per_L"] > low.truth_metrics["final_ethanol_g_per_L"]


def test_temperature_above_the_optimum_slows_growth_and_costs_ethanol() -> None:
    optimum = run(temperature_c=32.0)
    hot = run(temperature_c=35.0)
    assert hot.signatures["doubling_time_h"] > optimum.signatures["doubling_time_h"]
    assert hot.signatures["peak_ethanol_g_per_L"] < optimum.signatures["peak_ethanol_g_per_L"]


def test_more_oxygen_costs_ethanol_because_more_sugar_is_respired() -> None:
    low = run(do_setpoint_percent=10.0)
    high = run(do_setpoint_percent=40.0)
    assert (
        high.signatures["fermentative_glucose_fraction"]
        < low.signatures["fermentative_glucose_fraction"]
    )
    assert high.truth_metrics["final_ethanol_g_per_L"] < low.truth_metrics["final_ethanol_g_per_L"]


def test_replicate_spread_is_in_the_designed_band() -> None:
    ethanol, glycerol, dcw = [], [], []
    for index in range(6):
        sim = run(seed=BASE_SEED + index)
        ethanol.append(sim.truth_metrics["final_ethanol_g_per_L"])
        glycerol.append(sim.signatures["glycerol_final_g_per_L"])
        dcw.append(sim.truth_metrics["max_dcw_g_per_L"])
    for values, low, high in ((ethanol, 3.0, 9.0), (glycerol, 4.0, 11.0), (dcw, 3.0, 11.0)):
        cv = 100.0 * statistics.stdev(values) / statistics.fmean(values)
        assert low <= cv <= high


def test_underperforming_runs_lose_product_through_a_physical_cause(
    baseline: CleanSimulation,
) -> None:
    sim = run(anomaly_profile="underperforming")
    ratio = (
        sim.truth_metrics["final_ethanol_g_per_L"] / baseline.truth_metrics["final_ethanol_g_per_L"]
    )
    assert 0.50 <= ratio <= 0.78
    # The cause is visible: the fermentation stalls and leaves sugar in the vessel.
    assert sim.truth_metrics["residual_glucose_g_per_L"] > 10.0
    assert sim.signatures["doubling_time_h"] > baseline.signatures["doubling_time_h"]


def test_process_development_runs_deviate_deliberately(baseline: CleanSimulation) -> None:
    sim = run(anomaly_profile="process_development")
    assert sim.parameters["feed_start_h"] > baseline.parameters["feed_start_h"] + 1.5
    assert sim.rows != baseline.rows


def test_pathology_profile_leaves_the_clean_trajectory_alone(baseline: CleanSimulation) -> None:
    assert run(anomaly_profile="pathology").rows == baseline.rows


def test_the_sixty_hour_program_runs_past_its_sugar() -> None:
    sim = simulate_clean(
        RunRecipe(
            name="yeast_620",
            seed=BASE_SEED,
            **{
                **PROGRAM_610,
                "program": "FP-YEA-620",
                "duration_h": 60.0,
                "feed_start_h": 10.0,
                "induction_h": 10.0,
            },
        )
    )
    assert sim.signatures["glucose_depletion_h"] is not None
    assert sim.signatures["diauxic_shift_h"] is not None
    assert sim.signatures["peak_ethanol_h"] < 60.0
    assert sim.rows[-1]["Ethanol (g/L)"] < sim.signatures["peak_ethanol_g_per_L"]


def test_phases_and_events_stay_inside_the_run(baseline: CleanSimulation) -> None:
    assert [phase.phase_type for phase in baseline.phases] == ["batch", "production"]
    for phase in baseline.phases:
        assert 0.0 <= phase.start_time_hours < phase.end_time_hours <= 48.0
    for event in baseline.events:
        assert 0.0 <= event.time_hours <= 48.0


def test_assay_plan_only_delays_the_derived_columns(baseline: CleanSimulation) -> None:
    assert set(baseline.assay_plan) == {"Productivity (g/L/h)", "Yield (%)"}
    assert all(plan["from_h"] > 0.0 for plan in baseline.assay_plan.values())
    assert baseline.sample_times_h[0] == 0.0
    assert baseline.sample_times_h[-1] == pytest.approx(48.0)
