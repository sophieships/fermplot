"""Tests for the mechanistic Bacillus secreted-enzyme family."""

from __future__ import annotations

from itertools import pairwise

import pytest

from scripts.synth_data.models import RunRecipe
from scripts.synth_data.organisms.bacillus_secreted import (
    DEFAULTS,
    MEDIA,
    NITROGEN_LIMIT_G_PER_L,
    BacillusFamily,
    simulate_clean,
)
from scripts.synth_data.organisms.core import Context, State
from scripts.synth_data.organisms.parametric import CleanSimulation
from tests.synth_runtime_budget import within_runtime_budget

pytestmark = pytest.mark.synth

# FP-BAC-720 at 15 L is the program the bacillus-medium-ph study runs on.
STUDY_RECIPE = dict(
    name="bacillus_study_unit",
    seed=505001,
    model_key="bacillus_secreted",
    organism="Bacillus licheniformis",
    product="protease FP-720",
    program="FP-BAC-720",
    scale_l=15.0,
    duration_h=84.0,
    dt_h=0.05,
    feed_start_h=12.0,
    induction_h=20.0,
)
# FP-BAC-710: B. subtilis, 72 h, 2 L.
PROGRAM_710 = dict(
    STUDY_RECIPE,
    name="bacillus_710",
    organism="Bacillus subtilis",
    program="FP-BAC-710",
    scale_l=2.0,
    duration_h=72.0,
    feed_start_h=10.0,
    induction_h=18.0,
)


def run(**overrides) -> CleanSimulation:
    """Simulate one study recipe with overrides applied."""
    data = dict(STUDY_RECIPE)
    data.update(overrides)
    return simulate_clean(RunRecipe(**data))


@pytest.fixture(scope="module")
def baseline() -> CleanSimulation:
    """Return the default M1 / pH 7.0 study run."""
    return run()


def test_baseline_is_deterministic_and_physical(baseline, assert_synthetic_baseline):
    assert baseline == run()
    assert_synthetic_baseline(
        baseline,
        "bacillus_secreted",
        signed_columns={"Byproduct Carbon (mol)", "Specific Growth Rate (1/h)"},
    )
    assert baseline.balance["volume_closure_l"] < 0.01
    assert baseline.balance["clean_trajectory_carbon_audit"]["offgas_co2_carbon_mol"] > 0
    for column in ("Glucose Delivered (kg)", "Feed Delivered (kg)", "Base Weight (kg)"):
        values = [row[column] for row in baseline.rows]
        assert all(b >= a - 1e-9 for a, b in pairwise(values)), column


@pytest.mark.performance
def test_default_recipe_simulates_within_the_runtime_budget():
    with within_runtime_budget():
        run()


def test_planned_conditions_cover_the_contract_fields_and_are_echoed(baseline: CleanSimulation):
    assert set(baseline.planned_conditions) == set(DEFAULTS) | {"feed_start_h", "induction_h"}
    for key in DEFAULTS:
        assert key in baseline.recorded_conditions, key
    assert baseline.recorded_conditions["clone"] == "parent"
    assert baseline.recorded_conditions["medium"] == "M1"
    assert baseline.recorded_conditions["temperature_c"] == pytest.approx(37.0, abs=0.5)
    assert baseline.recorded_conditions["ph_setpoint"] == pytest.approx(7.0, abs=0.05)
    # Fields that do not apply to this family must not leak into the recorded dict.
    assert "production_temperature_c" not in baseline.recorded_conditions
    assert "temperature_shift_h" not in baseline.recorded_conditions


def test_every_planned_field_changes_the_trajectory(baseline: CleanSimulation):
    alternatives = {
        "temperature_c": 33.0,
        "ph_setpoint": 6.6,
        "do_setpoint_percent": 50.0,
        "feed_rate_g_l_h": 2.5,
        "inoculum_density": 0.12,
        "clone": "F",
        "medium": "M3",
    }
    assert set(alternatives) == set(DEFAULTS)
    for field, value in alternatives.items():
        assert run(**{field: value}).rows != baseline.rows, field


def test_growth_signature_sits_in_the_literature_band(baseline: CleanSimulation):
    signatures = baseline.signatures
    assert 0.8 <= signatures["doubling_time_h"] <= 1.5
    assert signatures["exponential_phase_r2"] >= 0.99
    assert 0.5 <= signatures["lag_h"] <= 3.0
    start, end = signatures["exponential_window_h"]
    assert end - start >= 4.0
    assert signatures["batch_glucose_depletion_h"] < STUDY_RECIPE["duration_h"]


def test_gas_signatures_stay_in_band(baseline: CleanSimulation):
    signatures = baseline.signatures
    # Overflow excretes acetate (degree of reduction 4.0, the same as glucose) and acetoin
    # (5.0); only the acetoin share lifts RQ above ~1.05.
    assert 1.10 <= signatures["rq_mean_batch"] <= 1.20
    assert 0.99 <= signatures["rq_mean_feed"] <= 1.06
    assert 0.98 <= signatures["rq_mean_production"] <= 1.06
    assert signatures["rq_mean_batch"] > signatures["rq_mean_feed"]
    assert signatures["rq_mean_batch"] > signatures["rq_mean_production"]
    assert 0.5 <= signatures["max_co2_offgas_percent"] <= 5.0
    assert signatures["peak_our_mmol_per_l_h"] > 50.0
    assert signatures["min_do_percent"] > 0.0


def test_dissolved_oxygen_never_rests_on_the_cascade_floor(baseline: CleanSimulation):
    dt_h = STUDY_RECIPE["dt_h"]
    starved = [row for row in baseline.rows if row["Time (h)"] > 2.0 and row["DO (%)"] < 5.0]
    # A dip at the feed restart is expected; hours spent on the floor are not.
    assert len(starved) * dt_h < 0.5


def test_batch_glucose_crashes_rather_than_falling_linearly(baseline: CleanSimulation):
    depletion = baseline.signatures["batch_glucose_depletion_h"]
    glucose = {row["Time (h)"]: row["Glucose (g/L)"] for row in baseline.rows}
    half = round(depletion / 2.0 / 0.05) * 0.05
    # At the midpoint of the batch a linear decline would have used half the glucose.
    assert glucose[round(half, 6)] > 0.7 * glucose[0.0]


def test_nitrogen_limitation_arrives_near_the_planned_induction(baseline: CleanSimulation):
    limitation = baseline.signatures["nitrogen_limitation_h"]
    assert abs(limitation - STUDY_RECIPE["induction_h"]) <= 4.0
    nitrogen = [row["Total Nitrogen (g/L)"] for row in baseline.rows]
    assert nitrogen[0] == pytest.approx(MEDIA["M1"][1], rel=0.02)
    assert min(nitrogen) < NITROGEN_LIMIT_G_PER_L
    assert min(nitrogen) >= 0.0


CTX = Context(RunRecipe(), dict(DEFAULTS), {}, 0.05, 1.0, 1.0)


def _ledger_family() -> BacillusFamily:
    return BacillusFamily(
        planned=dict(DEFAULTS),
        mu_max_ref=0.6,
        yxs=0.5,
        ms=0.0,
        alpha=0.0,
        beta=0.0,
        beta_protease=0.0,
        lysis_release=0.0,
        degradation_rate=0.0,
        feed_start_h=12.0,
        initial_nitrogen_g=1.0,
    )


def test_sample_takes_nitrogen_at_the_concentration_before_withdrawal():
    family = _ledger_family()
    state = State(1.0, 0.0, {}, 0.0, 0.95, 40.0, 37.0, 37.0, 7.0, sampled_l=0.05)
    family.rates(state, CTX)
    assert family.sampled_nitrogen_g == pytest.approx(0.05, abs=1e-15)
    assert family.free_nitrogen_g_per_l(state) == pytest.approx(1.0)
    family.rates(state, CTX)
    assert family.sampled_nitrogen_g == pytest.approx(0.05, abs=1e-15)


def test_sequential_and_pending_withdrawals_keep_the_nitrogen_concentration():
    family = _ledger_family()
    # 1.0 g in 1.0 L plus 0.05 L of feed at 4 g/L: 1.2 g in 1.05 L, 8/7 g/L.
    state = State(1.0, 0.0, {}, 0.0, 1.0, 40.0, 37.0, 37.0, 7.0, sampled_l=0.05)
    state.feed_l["glucose_feed"] = 0.05
    family.rates(state, CTX)
    assert family.sampled_nitrogen_g == pytest.approx(0.4 / 7)
    # Two 0.05 L samples withdrawn before the ledger is next charged.
    state.sampled_l = 0.15
    state.v = 0.9
    family.rates(state, CTX)
    assert family.sampled_nitrogen_g == pytest.approx(1.2 / 7)
    assert family.free_nitrogen_g_per_l(state) == pytest.approx(8 / 7)


def test_product_accumulates_after_limitation_then_protease_degrades_it(baseline: CleanSimulation):
    signatures = baseline.signatures
    final = baseline.rows[-1]
    assert final["Product Concentration (g/L)"] > baseline.rows[0]["Product Concentration (g/L)"]
    assert 2.0 <= signatures["titer_peak_g_per_L"] <= 8.0
    assert signatures["titer_peak_h"] > signatures["nitrogen_limitation_h"]
    assert signatures["titer_peak_h"] < STUDY_RECIPE["duration_h"]
    assert 0.10 <= signatures["titer_loss_after_peak_fraction"] <= 0.30
    assert signatures["max_protease_au_per_ml"] > 0.5
    protease = [row["Protease Activity (AU/mL)"] for row in baseline.rows]
    assert protease[-1] == pytest.approx(max(protease), rel=1e-3)


def test_acetate_overflows_in_batch_and_leaves_a_shoulder(baseline: CleanSimulation):
    signatures = baseline.signatures
    # visual_qa requires a peak of at least 2.0 g/L for this family.
    assert 2.0 <= signatures["max_acetate_g_per_L"] <= 5.0
    assert 0.3 <= signatures["final_acetate_g_per_L"] < signatures["max_acetate_g_per_L"]


def test_acetoin_is_a_hidden_pool_that_is_drawn_back_down(baseline: CleanSimulation):
    """Acetoin carries the overflow electrons that lift RQ; it has no column of its own."""
    assert "acetoin" not in " ".join(baseline.rows[0])
    byproduct = {row["Time (h)"]: row["Byproduct Carbon (mol)"] for row in baseline.rows}
    depletion = baseline.signatures["batch_glucose_depletion_h"]
    limitation = baseline.signatures["nitrogen_limitation_h"]
    depletion_time = min(byproduct, key=lambda time: abs(time - depletion))
    limitation_time = min(byproduct, key=lambda time: abs(time - limitation))
    assert abs(depletion_time - depletion) <= 0.005
    assert abs(limitation_time - limitation) <= 0.005
    # Unlike acetate, acetoin is re-assimilated once glucose stops repressing it.
    assert byproduct[depletion_time] > 0.1
    assert byproduct[limitation_time] < byproduct[depletion_time]


@pytest.mark.parametrize(
    ("field", "low", "high", "response", "expect_increase"),
    [
        ("medium", "M3", "M2", "max_protease_au_per_ml", True),
        ("ph_setpoint", 6.8, 7.2, "max_protease_au_per_ml", True),
        ("ph_setpoint", 6.8, 7.2, "titer_loss_after_peak_fraction", True),
        ("clone", "A", "F", "max_protease_au_per_ml", True),
        ("feed_rate_g_l_h", 3.5, 7.0, "max_dcw_g_per_L", True),
        ("temperature_c", 34.0, 37.0, "mu_max_fit_1_per_h", True),
    ],
)
def test_factor_moves_its_response_in_the_designed_direction(
    field: str,
    low: object,
    high: object,
    response: str,
    expect_increase: bool,
):
    low_value = run(**{field: low}).signatures[response]
    high_value = run(**{field: high}).signatures[response]
    assert (high_value > low_value) is expect_increase, (field, low_value, high_value)


def test_higher_ph_trades_protease_yield_against_product_retention():
    low = run(ph_setpoint=6.8)
    high = run(ph_setpoint=7.2)
    assert high.signatures["max_protease_au_per_ml"] > low.signatures["max_protease_au_per_ml"]
    assert high.truth_metrics["final_product_g_per_L"] < low.truth_metrics["final_product_g_per_L"]


def test_unknown_clone_and_medium_labels_are_accepted_deterministically():
    first = run(clone="Z9", medium="M7")
    second = run(clone="Z9", medium="M7")
    assert first.rows == second.rows
    assert first.recorded_conditions["clone"] == "Z9"
    assert first.recorded_conditions["medium"] == "M7"
    assert first.signatures["max_protease_au_per_ml"] > 0.5


def test_anomaly_profiles_behave_as_the_corpus_contract_requires(baseline: CleanSimulation):
    normal_titer = baseline.truth_metrics["final_product_g_per_L"]

    development = run(anomaly_profile="process_development")
    assert development.rows != baseline.rows
    assert development.parameters["feed_start_h"] > baseline.parameters["feed_start_h"]

    underperforming = run(anomaly_profile="underperforming")
    ratio = underperforming.truth_metrics["final_product_g_per_L"] / normal_titer
    assert 0.50 <= ratio <= 0.75
    # The cause is physical: more host protease, so more of the peak titer is lost.
    assert (
        underperforming.signatures["max_protease_au_per_ml"]
        > baseline.signatures["max_protease_au_per_ml"]
    )
    assert (
        underperforming.signatures["titer_loss_after_peak_fraction"]
        > baseline.signatures["titer_loss_after_peak_fraction"]
    )

    pathology = run(anomaly_profile="pathology")
    assert pathology.rows == baseline.rows


def test_second_program_runs_and_keeps_its_signatures():
    simulation = simulate_clean(RunRecipe(**PROGRAM_710))
    assert simulation.balance["clean_trajectory_carbon_audit"]["closure_fraction"] <= 0.03
    assert 0.8 <= simulation.signatures["doubling_time_h"] <= 1.5
    assert simulation.signatures["max_protease_au_per_ml"] > 0.5
    assert simulation.rows[-1]["Time (h)"] == pytest.approx(PROGRAM_710["duration_h"])
