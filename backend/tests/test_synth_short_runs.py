"""End-to-end report tests for synthetic runs harvested early."""

import csv
import json
from pathlib import Path

import pytest

from scripts.synth_data.models import RunRecipe
from scripts.synth_data.simulator import simulate_recipe

pytestmark = pytest.mark.synth


@pytest.mark.parametrize("model_key", ["ecoli_glucose", "ecoli_recombinant"])
def test_ecoli_harvest_before_induction_writes_batch_only_report(
    tmp_path: Path, model_key: str
) -> None:
    recipe = RunRecipe(model_key=model_key, duration_h=1.0)

    artifact = simulate_recipe(recipe, tmp_path)

    observations = list(csv.DictReader(artifact.csv_path.read_text().splitlines()))
    assert observations
    assert all(row["Product (kg)"] == "" for row in observations)
    truth = json.loads(artifact.truth_path.read_text())
    assert [phase["phase_type"] for phase in truth["phases"]] == ["batch"]
    assert [event["event_type"] for event in truth["events"]] == ["inoculation", "harvest"]
    signatures = truth["signatures"]
    assert signatures["acetate_at_induction_g_per_L"] is None
    assert signatures["rq_mean_production"] is None
    assert signatures["rq_max_production"] is None
    assert signatures["soluble_product_fraction"] is None
    assert signatures["min_do_percent"] is None
    recorded = truth["recorded_conditions"]
    assert recorded["do_setpoint_percent"] is None
    assert recorded["induction_h"] is None
    assert recorded["production_start_h"] is None
    assert recorded["inducer_mm"] is None
    assert recorded.get("production_temperature_c") is None
    assert truth["truth_metrics"]["final_product_g_per_L"] == 0.0


def test_ecoli_harvest_after_planned_but_before_actual_induction(tmp_path: Path) -> None:
    recipe = RunRecipe(duration_h=1.0, feed_start_h=1.0, induction_h=0.85)

    artifact = simulate_recipe(recipe, tmp_path)

    truth = json.loads(artifact.truth_path.read_text())
    assert [phase["phase_type"] for phase in truth["phases"]] == ["batch", "feed"]
    assert [event["event_type"] for event in truth["events"]] == [
        "inoculation",
        "feed_start",
        "harvest",
    ]
    assert truth["signatures"]["acetate_at_induction_g_per_L"] is None
    assert truth["recorded_conditions"]["do_setpoint_percent"] is None
    observations = list(csv.DictReader(artifact.csv_path.read_text().splitlines()))
    assert all(row["Product (kg)"] == "" for row in observations)


@pytest.mark.parametrize(
    "model_key",
    [
        "bacillus_secreted",
        "cho_fed_batch",
        "penicillium_penicillin",
        "pichia_methanol",
        "yeast_ethanol",
    ],
)
def test_harvest_before_do_reporting_window_writes_report(tmp_path: Path, model_key: str) -> None:
    artifact = simulate_recipe(RunRecipe(model_key=model_key, duration_h=1.0), tmp_path)

    assert artifact.csv_path.is_file()
    truth = json.loads(artifact.truth_path.read_text())
    assert truth["signatures"]["min_do_percent"] is None
    assert truth["recorded_conditions"]["do_setpoint_percent"] is None


def test_cho_harvest_before_feeding_reports_no_fed_glucose_range(tmp_path: Path) -> None:
    artifact = simulate_recipe(RunRecipe(model_key="cho_fed_batch", duration_h=6.0), tmp_path)

    truth = json.loads(artifact.truth_path.read_text())
    assert [phase["phase_type"] for phase in truth["phases"]] == ["batch"]
    assert [event["event_type"] for event in truth["events"]] == ["inoculation", "harvest"]
    assert truth["signatures"]["glucose_min_after_feed_start"] is None
    assert truth["signatures"]["glucose_max_after_feed_start"] is None
    assert truth["recorded_conditions"]["do_setpoint_percent"] is None


def test_bacillus_harvest_before_feeding_reports_zero_feed_rate(tmp_path: Path) -> None:
    artifact = simulate_recipe(RunRecipe(model_key="bacillus_secreted", duration_h=6.0), tmp_path)

    truth = json.loads(artifact.truth_path.read_text())
    assert [phase["phase_type"] for phase in truth["phases"]] == ["batch"]
    assert truth["recorded_conditions"]["feed_rate_g_l_h"] == 0.0
