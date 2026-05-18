"""Synthetic artifact orchestration."""

from __future__ import annotations

import copy
from pathlib import Path

from scripts.synth_data.csv_writer import write_csv
from scripts.synth_data.models import Artifact, CampaignRecipe, RunRecipe, SamplePoint
from scripts.synth_data.organisms.ecoli_glucose import simulate_clean
from scripts.synth_data.pathologies import apply_pathologies
from scripts.synth_data.sensors import sample_metric
from scripts.synth_data.truth_writer import write_truth

OFFLINE_METRICS = ["OD 600", "Product (kg)"]
PROCESS_METRICS = [
    "DO (%)",
    "Glucose Delivered (kg)",
    "Feed Delivered (kg)",
    "CER (mmol/L*hr)",
    "Vessel Weight (kg)",
    "pH",
    "Temperature (C)",
    "Agitation (RPM)",
    "Base Weight (kg)",
    "Vessel Volume (L)",
]
ASSAY_METRICS = [
    "Glucose (g/L)",
    "Dry Cell Weight (g/L)",
    "Product Concentration (g/L)",
    "Productivity (g/L/h)",
    "Yield (%)",
]


def simulate_recipe(recipe: RunRecipe, out_dir: Path) -> Artifact:
    """Generate one observed CSV and truth JSON sidecar."""
    clean = simulate_clean(recipe)
    series = _sample_series(clean.rows, recipe.seed)
    expected_flags = apply_pathologies(series, recipe.pathologies)
    slug = _safe_slug(recipe.name)
    csv_path = out_dir / f"run_{recipe.seed}_{slug}.csv"
    truth_path = out_dir / f"run_{recipe.seed}_{slug}.truth.json"
    truth: dict[str, object] = {
        "recipe": recipe.name,
        "seed": recipe.seed,
        "organism": recipe.organism,
        "parameters": clean.parameters,
        "truth_metrics": clean.truth_metrics,
        "balance": clean.balance,
        "pathologies": [spec.model_dump() for spec in recipe.pathologies],
        "expected_validation_flags": [flag.model_dump() for flag in expected_flags],
    }
    write_csv(csv_path, series)
    write_truth(truth_path, truth)
    return Artifact(csv_path=csv_path, truth_path=truth_path, truth=truth)


def simulate_campaign(
    campaign: CampaignRecipe,
    base_recipe: RunRecipe,
    out_dir: Path,
) -> list[Artifact]:
    """Generate all runs in a campaign."""
    artifacts: list[Artifact] = []
    for run in campaign.runs:
        recipe_data = base_recipe.model_dump()
        recipe_data.update(run.overrides)
        recipe_data["name"] = run.name
        recipe_data["seed"] = run.seed
        recipe_data["pathologies"] = [copy.deepcopy(spec) for spec in run.pathologies]
        artifacts.append(simulate_recipe(RunRecipe.model_validate(recipe_data), out_dir))
    return artifacts


def _sample_series(rows: list[dict[str, float]], seed: int) -> dict[str, list[SamplePoint]]:
    series: dict[str, list[SamplePoint]] = {}
    for metric in OFFLINE_METRICS:
        series[metric] = sample_metric(rows, metric, 4.0, seed=seed, noise_fraction=0.01)
    for metric in PROCESS_METRICS:
        series[metric] = sample_metric(rows, metric, 0.25, seed=seed, noise_fraction=0.002)
    for metric in ASSAY_METRICS:
        series[metric] = sample_metric(rows, metric, 4.0, seed=seed, noise_fraction=0.015)
    return series


def _safe_slug(value: str) -> str:
    return "".join(char.lower() if char.isalnum() else "_" for char in value).strip("_")
