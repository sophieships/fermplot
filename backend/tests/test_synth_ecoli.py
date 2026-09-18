"""Behaviour tests for the mechanistic E. coli glucose fed-batch family.

These assert the facts the induction DoE and the scale-up ladder are built on: the planned
conditions all reach the simulation, the carbon books close, growth is log-linear with a
literature doubling time, the induction factors move titer and acetate in the documented
directions (including the deliberate temperature x inducer interaction), and the anomaly
profiles differ from normal for a physical reason.
"""

from __future__ import annotations

from functools import lru_cache

import pytest

from scripts.synth_data.models import RunRecipe
from scripts.synth_data.organisms.ecoli_glucose import DEFAULTS, MEDIA, simulate_clean

ECP_101 = {
    "program": "FP-ECP-101",
    "duration_h": 48.0,
    "dt_h": 0.05,
    "feed_start_h": 7.0,
    "induction_h": 14.0,
}


@lru_cache(maxsize=None)
def _simulate(seed: int, overrides: tuple[tuple[str, object], ...]) -> object:
    return simulate_clean(RunRecipe(seed=seed, **ECP_101, **dict(overrides)), recombinant=True)


def run(seed: int = 42, **overrides) -> object:
    """Simulate one FP-ECP-101 run (memoised: these tests reuse the same handful of runs)."""
    return _simulate(seed, tuple(sorted(overrides.items())))


def test_simulation_is_deterministic_for_a_seed():
    first = run()
    second = run()

    assert first.rows == second.rows
    assert first.signatures == second.signatures
    assert first.recorded_conditions == second.recorded_conditions


def test_recorded_conditions_cover_every_planned_key():
    sim = run()

    assert set(sim.planned_conditions) == set(DEFAULTS) | {"feed_start_h", "induction_h"}
    missing = set(DEFAULTS) - set(sim.recorded_conditions)
    assert not missing, f"recorded_conditions is missing {sorted(missing)}"
    assert sim.recorded_conditions["clone"] == sim.planned_conditions["clone"]
    assert sim.recorded_conditions["medium"] == sim.planned_conditions["medium"]
    # Achieved values deviate from planned only slightly and deterministically.
    assert sim.recorded_conditions["inducer_mm"] == pytest.approx(
        sim.planned_conditions["inducer_mm"], rel=0.06
    )
    assert sim.recorded_conditions["inoculum_density"] == pytest.approx(
        sim.planned_conditions["inoculum_density"], rel=0.15
    )
    assert sim.recorded_conditions["temperature_c"] == pytest.approx(
        sim.planned_conditions["temperature_c"], abs=0.5
    )


@pytest.mark.parametrize(
    ("field", "low", "high"),
    [
        ("production_temperature_c", 25.0, 37.0),
        ("inducer_mm", 0.1, 1.0),
        ("feed_rate_g_l_h", 3.5, 5.5),
        ("temperature_c", 33.0, 39.0),
        ("ph_setpoint", 6.8, 7.2),
        ("do_setpoint_percent", 20.0, 40.0),
        ("inoculum_density", 0.09, 0.18),
    ],
)
def test_every_numeric_planned_field_changes_the_simulation(field, low, high):
    assert run(**{field: low}).rows != run(**{field: high}).rows


@pytest.mark.parametrize("clone", ["parent", "A", "B", "C", "D", "E", "F", "unlisted-clone"])
def test_clone_labels_are_accepted_and_matter(clone):
    sim = run(clone=clone)

    assert sim.recorded_conditions["clone"] == clone
    assert sim.truth_metrics["final_product_g_per_L"] > 0.0
    if clone != "parent":
        assert sim.rows != run().rows


@pytest.mark.parametrize("medium", [*MEDIA, "unlisted-lot"])
def test_medium_labels_are_accepted(medium):
    sim = run(medium=medium)

    assert sim.recorded_conditions["medium"] == medium
    assert sim.truth_metrics["max_dcw_g_per_L"] > 5.0


def test_carbon_closes_on_both_the_core_and_the_independent_audit():
    sim = run()

    assert sim.balance["carbon_closure_fraction"] <= 0.03
    assert sim.balance["clean_trajectory_carbon_audit"]["closure_fraction"] <= 0.03
    assert sim.balance["volume_closure_l"] <= 1e-4
    assert sim.balance["carbon_input_mol"] > 0.0


def test_growth_signature_sits_in_the_literature_band():
    signatures = run().signatures

    assert 0.9 <= signatures["doubling_time_h"] <= 1.25
    assert signatures["exponential_phase_r2"] >= 0.99
    assert 0.4 <= signatures["lag_h"] <= 2.0
    # The batch exhausts before the pump starts: that DO spike is the cue to feed.
    assert signatures["batch_glucose_depletion_h"] < ECP_101["feed_start_h"] + 0.5


def test_gas_and_oxygen_signatures_are_physical():
    signatures = run().signatures

    assert 1.0 <= signatures["rq_mean_batch"] <= 1.15
    assert 0.95 <= signatures["rq_mean_feed_phase"] <= 1.1
    assert 0.5 <= signatures["max_co2_offgas_percent"] <= 5.0
    assert signatures["min_do_percent"] >= 10.0
    assert 30.0 <= signatures["peak_our_mmol_per_l_h"] <= 350.0


def test_every_emitted_column_stays_non_negative():
    for row in run().rows:
        for column, value in row.items():
            if column in {"Time (h)", "Specific Growth Rate (1/h)"}:
                continue
            assert value >= -1e-9, f"{column} went negative at {row['Time (h)']} h"


def test_production_temperature_has_an_optimum_at_30_c():
    titers = {
        temperature: run(production_temperature_c=temperature).truth_metrics[
            "final_product_g_per_L"
        ]
        for temperature in (25.0, 30.0, 37.0)
    }
    soluble = {
        temperature: run(production_temperature_c=temperature).signatures[
            "soluble_product_fraction"
        ]
        for temperature in (25.0, 30.0, 37.0)
    }

    assert titers[30.0] > titers[25.0] > titers[37.0]
    # 37 C makes more polypeptide but most of it lands in inclusion bodies.
    assert soluble[25.0] > soluble[30.0] > soluble[37.0]
    assert soluble[37.0] < 0.45


def test_inducer_raises_titer_with_a_saturating_response():
    titers = [
        run(inducer_mm=level).truth_metrics["final_product_g_per_L"] for level in (0.1, 0.5, 1.0)
    ]

    assert titers[0] < titers[1] < titers[2]
    assert (titers[2] - titers[1]) < (titers[1] - titers[0])


def test_hot_hard_induction_overshoots_the_acetate_limit():
    """The deliberate two-factor interaction of the induction DoE."""
    corner = run(production_temperature_c=37.0, inducer_mm=1.0).signatures
    hot_only = run(production_temperature_c=37.0, inducer_mm=0.1).signatures
    strong_only = run(production_temperature_c=30.0, inducer_mm=1.0).signatures
    mild = run(production_temperature_c=25.0, inducer_mm=0.1).signatures

    assert corner["max_acetate_g_per_L"] > 2.0
    assert hot_only["max_acetate_g_per_L"] < 2.0
    assert strong_only["max_acetate_g_per_L"] < 2.0
    assert mild["max_acetate_g_per_L"] < 1.5
    # Acetate overflow shows up in the off-gas as an RQ above 1.1.
    assert corner["rq_max_production"] > 1.09
    assert corner["rq_max_production"] > mild["rq_max_production"]
    # The batch overflow peak is consumed again before induction.
    assert corner["acetate_at_induction_g_per_L"] < 0.3


def test_batch_acetate_peak_is_modest_and_reconsumed():
    signatures = run(production_temperature_c=25.0, inducer_mm=0.1).signatures

    assert 0.7 <= signatures["max_acetate_g_per_L"] <= 1.5
    assert signatures["acetate_at_induction_g_per_L"] < 0.3


def test_scale_changes_oxygen_transfer_but_not_titer():
    small = run(scale_l=2.0)
    large = run(scale_l=2000.0)

    assert large.truth_metrics["final_product_g_per_L"] == pytest.approx(
        small.truth_metrics["final_product_g_per_L"], rel=0.05
    )
    assert large.signatures["min_do_percent"] < small.signatures["min_do_percent"]
    assert large.signatures["max_co2_offgas_percent"] < small.signatures["max_co2_offgas_percent"]


def test_anomaly_profiles_behave_as_the_corpus_contract_says():
    normal = {seed: run(seed=seed) for seed in (201, 202, 203)}
    normal_mean = sum(sim.truth_metrics["final_product_g_per_L"] for sim in normal.values()) / len(
        normal
    )

    for seed, reference in normal.items():
        under = run(seed=seed, anomaly_profile="underperforming")
        ratio = under.truth_metrics["final_product_g_per_L"] / normal_mean
        assert 0.45 <= ratio <= 0.80, f"underperforming seed {seed} landed at {ratio:.2f}x"
        # The cause is physical: lower qP and earlier lysis, so biomass drops too.
        assert under.truth_metrics["max_dcw_g_per_L"] < reference.truth_metrics["max_dcw_g_per_L"]
        assert under.parameters["anomaly_qp_factor"] < 1.0
        assert under.parameters["anomaly_death_factor"] > 1.0

    development = run(seed=201, anomaly_profile="process_development")
    assert development.parameters["feed_start_h"] > ECP_101["feed_start_h"] + 0.5

    # Sensor pathologies are applied downstream, so the clean trajectory is the normal one.
    assert run(seed=201, anomaly_profile="pathology").rows == run(seed=201).rows


def test_short_plasmid_program_still_produces_a_sane_run():
    sim = simulate_clean(
        RunRecipe(
            seed=301,
            program="FP-PLD-202",
            duration_h=36.0,
            dt_h=0.05,
            feed_start_h=6.0,
            induction_h=13.0,
        ),
        recombinant=True,
    )

    assert sim.signatures["batch_glucose_depletion_h"] < 6.5
    assert sim.signatures["min_do_percent"] >= 10.0
    assert sim.truth_metrics["final_product_g_per_L"] > 0.5
    assert 10.0 <= sim.truth_metrics["max_dcw_g_per_L"] <= 40.0
    assert sim.balance["clean_trajectory_carbon_audit"]["closure_fraction"] <= 0.03
