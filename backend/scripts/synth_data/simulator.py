"""Synthetic artifact orchestration."""

from __future__ import annotations

import copy
import json
from pathlib import Path

from scripts.synth_data.csv_writer import write_csv
from scripts.synth_data.models import (
    Artifact,
    CampaignRecipe,
    RunRecipe,
    SamplePoint,
    SeriesGroup,
    SyntheticRunManifest,
)
from scripts.synth_data.organisms.registry import get_simulator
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
    clean = get_simulator(recipe.model_key)(recipe)
    groups = _series_groups(clean, recipe)
    series = _sample_series(clean.rows, recipe.seed, groups)
    expected_flags = apply_pathologies(series, recipe.pathologies)
    slug = _safe_slug(recipe.name)
    csv_path = out_dir / f"run_{recipe.seed}_{slug}.csv"
    truth_path = out_dir / f"run_{recipe.seed}_{slug}.truth.json"
    # The legacy ecoli_glucose CleanSimulation predates phases/events, so fall
    # back to default anchors for simulators that do not supply them.
    phases = getattr(clean, "phases", _default_phases(recipe))
    events = getattr(clean, "events", _default_events(recipe))
    truth: dict[str, object] = {
        "recipe": recipe.name,
        "seed": recipe.seed,
        "model_key": recipe.model_key,
        "organism": recipe.organism,
        "product": recipe.product,
        "operation_mode": recipe.operation_mode,
        "program": recipe.program,
        "site": recipe.site,
        "scale_l": recipe.scale_l,
        "anomaly_profile": recipe.anomaly_profile,
        "tags": recipe.tags,
        "parameters": clean.parameters,
        "truth_metrics": clean.truth_metrics,
        "balance": clean.balance,
        "phases": phases,
        "events": events,
        "series_groups": [group.model_dump() for group in groups],
        "pathologies": [spec.model_dump() for spec in recipe.pathologies],
        "expected_validation_flags": [flag.model_dump() for flag in expected_flags],
    }
    write_csv(csv_path, series, groups)
    write_truth(truth_path, truth)
    manifest = _manifest_entry(
        recipe=recipe,
        csv_path=csv_path,
        truth_path=truth_path,
        out_dir=out_dir,
        phases=phases,
        events=events,
    )
    return Artifact(csv_path=csv_path, truth_path=truth_path, truth=truth, manifest=manifest)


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
        recipe_data["model_key"] = run.recipe
        recipe_data["pathologies"] = [copy.deepcopy(spec) for spec in run.pathologies]
        artifacts.append(simulate_recipe(RunRecipe.model_validate(recipe_data), out_dir))
    _write_manifest(out_dir / "manifest.jsonl", artifacts)
    return artifacts


def _sample_series(
    rows: list[dict[str, float]],
    seed: int,
    groups: list[SeriesGroup],
) -> dict[str, list[SamplePoint]]:
    if not rows:
        raise ValueError("simulator produced no rows to sample")
    series: dict[str, list[SamplePoint]] = {}
    for group in groups:
        for metric in group.metrics:
            if metric not in rows[0]:
                raise ValueError(
                    f"series group {group.name!r} declares metric {metric!r} "
                    "not produced by the simulator"
                )
            series[metric] = sample_metric(
                rows,
                metric,
                group.interval_h,
                seed=seed,
                noise_fraction=group.noise_fraction,
            )
    return series


def _series_groups(clean: object, recipe: RunRecipe) -> list[SeriesGroup]:
    # Parametric simulators declare their own series_groups; the legacy
    # ecoli_glucose-based models do not, so supply fixed layouts here.
    raw_groups = getattr(clean, "series_groups", None)
    if raw_groups is not None:
        return [SeriesGroup.model_validate(group) for group in raw_groups]
    if recipe.model_key == "ecoli_recombinant":
        return [
            SeriesGroup(
                name="offline",
                time_column="Time (h)",
                metrics=["OD 600", "Product (kg)"],
                interval_h=4.0,
                noise_fraction=0.01,
            ),
            SeriesGroup(
                name="process",
                time_column="Time (h).1",
                metrics=PROCESS_METRICS + ["OUR (mmol/L*hr)"],
                interval_h=0.25,
                noise_fraction=0.002,
            ),
            SeriesGroup(
                name="assay",
                time_column="Time (h).2",
                metrics=ASSAY_METRICS + ["Acetate (g/L)"],
                interval_h=4.0,
                noise_fraction=0.015,
            ),
        ]
    return [
        SeriesGroup(
            name="offline",
            time_column="Time (h)",
            metrics=OFFLINE_METRICS,
            interval_h=4.0,
            noise_fraction=0.01,
        ),
        SeriesGroup(
            name="process",
            time_column="Time (h).1",
            metrics=PROCESS_METRICS,
            interval_h=0.25,
            noise_fraction=0.002,
        ),
        SeriesGroup(
            name="assay",
            time_column="Time (h).2",
            metrics=ASSAY_METRICS,
            interval_h=4.0,
            noise_fraction=0.015,
        ),
    ]


def _manifest_entry(
    *,
    recipe: RunRecipe,
    csv_path: Path,
    truth_path: Path,
    out_dir: Path,
    phases: list[dict[str, object]],
    events: list[dict[str, object]],
) -> SyntheticRunManifest:
    expected_tags = [
        recipe.anomaly_profile,
        recipe.model_key,
        "golden_batch_candidate" if recipe.anomaly_profile == "normal" else "investigate",
    ]
    return SyntheticRunManifest(
        run_name=recipe.name,
        seed=recipe.seed,
        model_key=recipe.model_key,
        organism=recipe.organism,
        product=recipe.product,
        operation_mode=recipe.operation_mode,
        program=recipe.program,
        site=recipe.site,
        scale_l=recipe.scale_l,
        anomaly_profile=recipe.anomaly_profile,
        run_start_day=recipe.run_start_day,
        csv_path=str(csv_path.relative_to(out_dir)),
        truth_path=str(truth_path.relative_to(out_dir)),
        tags=recipe.tags,
        phases=phases,
        events=events,
        expected_demo_tags=expected_tags,
    )


def _write_manifest(path: Path, artifacts: list[Artifact]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as handle:
        for artifact in artifacts:
            if artifact.manifest is not None:
                handle.write(json.dumps(artifact.manifest.model_dump(), sort_keys=True) + "\n")


def _default_events(recipe: RunRecipe) -> list[dict[str, object]]:
    return [
        {"event_type": "inoculation", "time_hours": 0.0, "description": "Inoculation"},
        {
            "event_type": "feed_start",
            "time_hours": round(recipe.feed_start_h, 3),
            "description": "Feed start",
        },
        {"event_type": "harvest", "time_hours": recipe.duration_h, "description": "Harvest"},
    ]


def _default_phases(recipe: RunRecipe) -> list[dict[str, object]]:
    return [
        {
            "phase_type": "batch",
            "start_time_hours": 0.0,
            "end_time_hours": round(recipe.feed_start_h, 3),
        },
        {
            "phase_type": "production",
            "start_time_hours": round(recipe.feed_start_h, 3),
            "end_time_hours": recipe.duration_h,
        },
    ]


def _safe_slug(value: str) -> str:
    return "".join(char.lower() if char.isalnum() else "_" for char in value).strip("_")
