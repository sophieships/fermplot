"""Serialized observation identities and conservation checks."""

import csv
import json

import pytest

from scripts.synth_data.models import RunRecipe
from scripts.synth_data.serialized_audit import audit_serialized_artifact, read_observed_csv
from scripts.synth_data.simulator import simulate_recipe


@pytest.mark.parametrize("model", ["ecoli_glucose", "bacillus_secreted", "pichia_methanol", "yeast_ethanol", "penicillium_penicillin", "cho_fed_batch"])
def test_serialized_observation_audit(model, tmp_path):
    artifact = simulate_recipe(RunRecipe(model_key=model, seed=42), tmp_path)
    report = audit_serialized_artifact(artifact.csv_path, artifact.truth_path)
    assert report["passed"], report
    assert report["unobserved_model_ledgers"]
    assert report["carbon"]["tolerance_mol"] > 0
    assert "Byproduct Carbon (mol)" not in artifact.csv_path.read_text().splitlines()[0]


def _mutate(path, metric, multiplier):
    with path.open(newline="") as handle:
        rows = list(csv.reader(handle))
    column = rows[0].index(metric)
    for row in reversed(rows[1:]):
        if row[column] and float(row[column]) > 0:
            row[column] = str(float(row[column]) * multiplier)
            break
    with path.open("w", newline="") as handle:
        csv.writer(handle).writerows(rows)


@pytest.mark.parametrize("metric,section", [("Ethanol (g/L)", "relationship_failures"), ("Glucose Delivered (kg)", "carbon"), ("CO2 (%)", "offgas")])
def test_audit_recomputes_mutated_csv(metric, section, tmp_path):
    artifact = simulate_recipe(RunRecipe(model_key="yeast_ethanol", seed=42), tmp_path)
    _mutate(artifact.csv_path, metric, 10)
    report = audit_serialized_artifact(artifact.csv_path, artifact.truth_path)
    assert not report["passed"]
    if section == "relationship_failures":
        assert report[section]
    else:
        assert not report[section]["passed"]


def test_qp_and_ivcd_use_observed_cell_density(tmp_path):
    artifact = simulate_recipe(RunRecipe(model_key="cho_fed_batch", seed=42), tmp_path)
    truth = json.loads(artifact.truth_path.read_text())
    series = read_observed_csv(artifact.csv_path, truth["series_groups"])
    density = series["Viable Cell Density (10^6 cells/mL)"]
    expected = sum((a.value + b.value) * (b.time_h - a.time_h) / 48 for a, b in zip(density, density[1:]))
    assert series["IVCD (10^6 cell day/mL)"][-1].value == pytest.approx(expected, abs=1e-5)
    _mutate(artifact.csv_path, "Viable Cell Density (10^6 cells/mL)", 2)
    assert audit_serialized_artifact(artifact.csv_path, artifact.truth_path)["relationship_failures"]
