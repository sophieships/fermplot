"""Tests for the v0.2 synthetic bioprocess data generator."""

from __future__ import annotations

import hashlib
import json

from scripts.synth_data.generate import _load_campaign
from scripts.synth_data.models import RunRecipe
from scripts.synth_data.simulator import simulate_campaign, simulate_recipe


def test_single_recipe_writes_csv_and_truth(tmp_path):
    artifact = simulate_recipe(RunRecipe(seed=42), tmp_path)

    assert artifact.csv_path.exists()
    assert artifact.truth_path.exists()
    assert artifact.csv_path.read_text().startswith(
        "Time (h),OD 600,Product (kg),Time (h).1,DO (%)"
    )
    truth = json.loads(artifact.truth_path.read_text())
    assert truth["balance"]["carbon_closure_fraction"] <= 0.02
    carbon_audit = truth["balance"]["independent_carbon_audit"]
    assert carbon_audit["closure_fraction"] <= 0.02
    assert carbon_audit["residual_substrate_carbon_mol"] >= 0
    assert carbon_audit["biomass_carbon_mol"] > 0
    assert carbon_audit["product_carbon_mol"] > 0
    assert carbon_audit["offgas_co2_carbon_mol"] > 0
    assert carbon_audit["byproduct_carbon_mol"] >= 0
    assert (
        abs(carbon_audit["accounted_carbon_mol"] - carbon_audit["input_carbon_mol"])
        / carbon_audit["input_carbon_mol"]
        <= 0.02
    )
    assert truth["balance"]["gas_closure_fraction"] <= 0.05
    assert truth["balance"]["volume_closure_l"] == 0.0
    assert truth["truth_metrics"]["final_product_g_per_L"] > 0
    assert 0.3 <= truth["truth_metrics"]["Yxs_observed_g_per_g"] <= 0.7
    assert 0.3 <= truth["truth_metrics"]["mu_max_observed_1_per_h"] <= 0.9
    assert 20 <= truth["truth_metrics"]["peak_OUR_mmol_per_L_per_h"] <= 800
    assert truth["truth_metrics"]["max_dcw_g_per_L"] <= 60


def test_generator_is_deterministic(tmp_path):
    first = simulate_recipe(RunRecipe(seed=7), tmp_path / "first")
    second = simulate_recipe(RunRecipe(seed=7), tmp_path / "second")

    first_hash = hashlib.sha256(first.csv_path.read_bytes()).hexdigest()
    second_hash = hashlib.sha256(second.csv_path.read_bytes()).hexdigest()
    assert first_hash == second_hash
    assert first.truth == second.truth


def test_quality_rule_campaign_declares_expected_pathologies(tmp_path):
    campaign = _load_campaign("quality_rule_test_suite")
    artifacts = simulate_campaign(campaign, RunRecipe(), tmp_path)

    expected_by_recipe = {
        artifact.truth["recipe"]: artifact.truth["expected_validation_flags"]
        for artifact in artifacts
    }
    assert expected_by_recipe["clean"] == []
    assert expected_by_recipe["do_probe_spike"] == [
        {"metric": "DO (%)", "rule": "spike", "time_hours": 12.5, "start_h": None, "end_h": None}
    ]
    assert expected_by_recipe["ph_probe_flatline"][0]["rule"] == "flatline"
    assert expected_by_recipe["temp_warmup"][0]["rule"] == "warmup"
    assert expected_by_recipe["negative_glucose"][0]["rule"] == "impossible"
    assert expected_by_recipe["range_excursion"][0]["rule"] == "range"
    assert expected_by_recipe["dropout"] == []


def test_comparison_campaign_has_25_runs_and_low_product_contrast(tmp_path):
    campaign = _load_campaign("comparison_25run_screen")
    artifacts = simulate_campaign(campaign, RunRecipe(), tmp_path)

    assert len(artifacts) == 25
    final_products = {
        artifact.truth["recipe"]: artifact.truth["truth_metrics"]["final_product_g_per_L"]
        for artifact in artifacts
    }
    normal_products = [
        value
        for name, value in final_products.items()
        if not name.startswith("comparison_low_product")
    ]
    low_products = [
        value for name, value in final_products.items() if name.startswith("comparison_low_product")
    ]
    assert max(low_products) < sum(normal_products) / len(normal_products)
