"""Behaviour tests for the mechanistic CHO fed-batch mAb family.

These assert the facts the feed-strategy DoE and the manufacturing campaign are built on:
planned conditions reach the simulation and come back as recorded ones, the carbon books
close, the growth/viability/lactate/osmolality trajectory matches the shape the literature
describes, the two designed factors move titer in the documented directions, and the anomaly
profiles differ from normal through a physical cause.
"""

from __future__ import annotations

from functools import lru_cache
from itertools import pairwise

import pytest

from scripts.synth_data.models import RunRecipe
from scripts.synth_data.organisms.cho_fed_batch import DEFAULTS, MEDIA, simulate_clean

pytestmark = pytest.mark.synth

MAB_310 = {
    "program": "FP-MAB-310",
    "model_key": "cho_fed_batch",
    "duration_h": 336.0,
    "dt_h": 0.25,
    "feed_start_h": 72.0,
    "induction_h": 72.0,
    "scale_l": 2.0,
}
MAB_411 = {
    "program": "FP-MAB-411",
    "model_key": "cho_fed_batch",
    "duration_h": 312.0,
    "dt_h": 0.25,
    "feed_start_h": 72.0,
    "induction_h": 72.0,
    "scale_l": 2000.0,
}


@lru_cache(maxsize=None)
def _simulate(seed: int, campaign: str, overrides: tuple[tuple[str, object], ...]) -> object:
    program = MAB_411 if campaign == "FP-MAB-411" else MAB_310
    return simulate_clean(RunRecipe(seed=seed, **program, **dict(overrides)))


def run(seed: int = 42, program: dict | None = None, **overrides) -> object:
    """Simulate one CHO run (memoised: these tests reuse the same handful of runs)."""
    campaign = (program or MAB_310)["program"]
    return _simulate(seed, campaign, tuple(sorted(overrides.items())))


def test_baseline_is_deterministic_and_physical(assert_synthetic_baseline):
    first = run()
    _simulate.cache_clear()
    assert first == run()
    assert_synthetic_baseline(first, "cho_fed_batch")
    assert first.balance["volume_closure_l"] <= 1e-4
    assert first.balance["initial_working_volume_l"] == 0.5 * first.balance["vessel_capacity_l"]


def test_recorded_conditions_cover_every_planned_key():
    sim = run()

    assert set(sim.planned_conditions) == set(DEFAULTS) | {"feed_start_h", "induction_h"}
    missing = set(DEFAULTS) - set(sim.recorded_conditions)
    assert not missing, f"recorded_conditions is missing {sorted(missing)}"
    assert sim.recorded_conditions["feed_bolus_percent_per_day"] == pytest.approx(
        sim.planned_conditions["feed_bolus_percent_per_day"], rel=0.08
    )
    assert sim.recorded_conditions["inoculum_density"] == pytest.approx(
        sim.planned_conditions["inoculum_density"], rel=0.15
    )
    assert sim.recorded_conditions["production_temperature_c"] == pytest.approx(
        sim.planned_conditions["production_temperature_c"], abs=0.5
    )
    assert sim.recorded_conditions["temperature_shift_h"] == pytest.approx(
        sim.planned_conditions["temperature_shift_h"], abs=0.1
    )


@pytest.mark.parametrize(
    ("field", "low", "high"),
    [
        ("feed_bolus_percent_per_day", 3.0, 7.0),
        ("temperature_shift_h", 120.0, 168.0),
        ("production_temperature_c", 32.0, 34.0),
        ("temperature_c", 36.0, 37.0),
        ("ph_setpoint", 6.8, 7.2),
        ("do_setpoint_percent", 30.0, 60.0),
        ("inoculum_density", 0.3, 0.8),
    ],
)
def test_every_numeric_planned_field_changes_the_simulation(field, low, high):
    assert run(**{field: low}).rows != run(**{field: high}).rows


@pytest.mark.parametrize("clone", ["parent", "A", "B", "C", "D", "E", "F", "unlisted-clone"])
def test_clone_labels_are_accepted(clone):
    sim = run(clone=clone)

    assert sim.recorded_conditions["clone"] == clone
    assert sim.signatures["titer_g_per_L"] > 0.5


@pytest.mark.parametrize("medium", [*MEDIA, "ML-2501"])
def test_medium_labels_are_accepted(medium):
    sim = run(medium=medium)

    assert sim.recorded_conditions["medium"] == medium
    assert sim.signatures["peak_vcd"] > 8.0


def test_growth_and_harvest_signatures_sit_in_the_literature_bands():
    signatures = run().signatures

    assert 22.0 <= signatures["doubling_time_h"] <= 28.0
    assert signatures["exponential_phase_r2"] >= 0.99
    assert 12.0 <= signatures["peak_vcd"] <= 20.0
    assert 5.0 <= signatures["peak_vcd_day"] <= 8.5
    assert 3.0 <= signatures["titer_g_per_L"] <= 5.0
    assert 70.0 <= signatures["final_viability_percent"] <= 85.0
    assert signatures["max_osmolality_mOsm_per_kg"] <= 400.0
    assert signatures["max_ammonia_mM"] <= 6.0
    assert 0.5 <= signatures["max_co2_offgas_percent"] <= 5.0
    assert 0.95 <= signatures["rq_mean_growth"] <= 1.15


def test_glucose_runs_as_a_sawtooth_inside_the_operating_band():
    signatures = run().signatures

    assert signatures["glucose_min_after_feed_start"] >= 1.0
    assert signatures["glucose_max_after_feed_start"] <= 6.5
    assert signatures["bolus_count"] >= 10


def test_lactate_peaks_then_switches_to_consumption_near_the_shift():
    sim = run()
    signatures = sim.signatures
    shift_day = sim.planned_conditions["temperature_shift_h"] / 24.0

    assert 2.0 <= signatures["max_lactate_g_per_L"] <= 4.5
    assert abs(signatures["lactate_switch_day"] - shift_day) <= 1.5
    final = sim.rows[-1]["Lactate (g/L)"]
    assert final < signatures["max_lactate_g_per_L"] * 0.75


def test_titer_keeps_rising_after_the_vcd_peak():
    signatures = run().signatures

    assert signatures["titer_rise_after_peak_vcd_g_per_L"] > 0.5 * signatures["titer_g_per_L"]


def test_viability_falls_and_never_recovers_meaningfully():
    rows = run().rows
    viability = [row["Viability (%)"] for row in rows]

    assert viability[0] > 95.0
    assert viability[-1] < viability[0]
    # No visible resurrection: the trace is monotone within measurement-scale tolerance.
    assert max(later - earlier for earlier, later in pairwise(viability)) < 0.05


def test_more_feed_raises_titer_until_the_osmolality_penalty():
    results = {bolus: run(feed_bolus_percent_per_day=bolus).signatures for bolus in (3.0, 5.0, 7.0)}

    assert results[5.0]["titer_g_per_L"] > results[3.0]["titer_g_per_L"]
    assert results[7.0]["max_osmolality_mOsm_per_kg"] > results[3.0]["max_osmolality_mOsm_per_kg"]
    # The penalty is paid in viability, not by a scalar on the output.
    assert results[7.0]["final_viability_percent"] < results[3.0]["final_viability_percent"]
    spread = results[7.0]["titer_g_per_L"] - results[3.0]["titer_g_per_L"]
    assert spread / results[3.0]["titer_g_per_L"] >= 0.15


def test_a_later_temperature_shift_buys_cells_and_costs_productivity():
    early = run(temperature_shift_h=120.0).signatures
    late = run(temperature_shift_h=168.0).signatures

    assert late["peak_vcd"] > early["peak_vcd"]
    assert late["peak_vcd_day"] > early["peak_vcd_day"]
    assert late["mean_qp_pg_per_cell_day"] < early["mean_qp_pg_per_cell_day"]
    assert late["titer_g_per_L"] > early["titer_g_per_L"]


def test_replicate_spread_at_the_centre_point_is_a_few_percent():
    titers = [
        run(seed=seed, feed_bolus_percent_per_day=5.0, temperature_shift_h=144.0).signatures[
            "titer_g_per_L"
        ]
        for seed in (401, 402, 403, 404, 405, 406)
    ]
    mean = sum(titers) / len(titers)
    variance = sum((value - mean) ** 2 for value in titers) / (len(titers) - 1)
    cv = 100.0 * variance**0.5 / mean

    assert 3.0 <= cv <= 9.0, f"replicate CV landed at {cv:.2f} %"


def test_campaign_program_lands_inside_its_declared_titer_range():
    for seed in (501, 502, 503):
        signatures = run(seed=seed, program=MAB_411).signatures
        assert 3.5 <= signatures["titer_g_per_L"] <= 6.0
        assert signatures["final_viability_percent"] >= 70.0


def test_anomaly_profiles_behave_as_the_corpus_contract_says():
    from app.db.corpus.studies import StudyResponse
    from scripts.synth_data.studies.definitions import CHO_CAMPAIGN

    campaign_titer = next(
        response
        for response in CHO_CAMPAIGN.responses
        if isinstance(response, StudyResponse) and response.metric_code == "product_concentration"
    )
    assert campaign_titer.range_low is not None and campaign_titer.range_high is not None
    for seed in (501, 502, 503):
        normal = run(seed=seed, program=MAB_411).signatures
        under = run(seed=seed, program=MAB_411, anomaly_profile="underperforming").signatures
        ratio = under["titer_g_per_L"] / normal["titer_g_per_L"]
        assert 0.40 <= ratio <= 0.80, f"underperforming seed {seed} landed at {ratio:.2f}x"
        assert under["titer_g_per_L"] < 3.5
        assert under["final_viability_percent"] < 70.0

        development_run = run(seed=seed, program=MAB_411, anomaly_profile="process_development")
        development = development_run.signatures
        assert campaign_titer.range_low <= development["titer_g_per_L"] <= campaign_titer.range_high
        assert development_run.recorded_conditions["temperature_shift_h"] == (
            development_run.planned_conditions["temperature_shift_h"] + 24.0
        )
        assert development["peak_vcd"] > normal["peak_vcd"]

    # Sensor pathologies are applied downstream, so the clean trajectory is the normal one.
    assert run(seed=501, anomaly_profile="pathology").rows == run(seed=501).rows


def test_two_thousand_litre_scale_runs_and_closes_its_books():
    sim = run(program=MAB_411)

    assert sim.balance["clean_trajectory_carbon_audit"]["closure_fraction"] <= 0.03
    assert sim.signatures["min_do_percent"] > 0.5
    assert sim.rows[0]["Vessel Volume (L)"] == pytest.approx(1000.0, rel=1e-6)


def test_yield_inputs_are_exported_with_assay_and_feed_categories():
    from app.db.seeds.metrics import get_metrics

    groups = {group["name"]: group["metrics"] for group in run().series_groups}
    assert "Amino Acids (g/L)" in groups["assay"]
    assert {"Glucose Delivered (kg)", "Amino Acids Delivered (kg)"} <= set(groups["process"])
    catalog = {metric["code"]: metric for metric in get_metrics()}
    assert catalog["amino_acids"]["measurement_category"] == "offline_assay"
    assert catalog["amino_acids_delivered"]["measurement_category"] == "process_variable"


def test_cascade_retains_transfer_across_nutrient_bolus(monkeypatch):
    from scripts.synth_data.organisms import cho_fed_batch, core
    from scripts.synth_data.studies.definitions import CHO_FEED_DOE
    from scripts.synth_data.studies.recipes import study_runs

    original = core.run_reactor
    physical_do = []

    def capture(recipe, family, config, feeds, **kwargs):
        result = original(recipe, family, config, feeds, **kwargs)
        physical_do.extend(
            row["DO (%)"] - result.calibration["do_probe_offset_percent"] for row in result.rows
        )
        return result

    monkeypatch.setattr(cho_fed_batch, "run_reactor", capture)
    recipe = next(run for run in study_runs(CHO_FEED_DOE) if run.seed == 502003)
    simulate_clean(RunRecipe.model_validate(recipe.overrides))
    assert min(physical_do) >= 20.0


@pytest.mark.parametrize(
    ("study_name", "expected_boluses"),
    [
        # 336 h harvest: boluses at 72, 96, ..., 312 h; the 336 h one is never due.
        ("CHO_FEED_DOE", 11),
        # 312 h harvest: boluses at 72, 96, ..., 288 h; the 312 h one falls after 300 h.
        ("CHO_CAMPAIGN", 10),
    ],
)
def test_every_run_in_a_cho_study_gets_the_same_bolus_count(study_name, expected_boluses):
    from scripts.synth_data.studies import definitions
    from scripts.synth_data.studies.recipes import study_runs

    runs = study_runs(getattr(definitions, study_name))
    counts = {
        recipe.overrides["name"]: simulate_clean(
            RunRecipe.model_validate(recipe.overrides)
        ).signatures["bolus_count"]
        for recipe in runs
    }
    assert set(counts.values()) == {expected_boluses}, counts
