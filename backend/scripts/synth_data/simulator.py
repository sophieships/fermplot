"""Synthetic artifact orchestration."""

from __future__ import annotations

import copy
import json
from dataclasses import asdict
from pathlib import Path

from app.core.csv_processor import CSVProcessor
from app.core.digests import ASCII_COMPACT, canonical_digest, sha256_hex
from app.db.corpus.fingerprint import (
    entry_fingerprint as _entry_fingerprint,
)
from app.db.corpus.fingerprint import (
    manifest_fingerprint_payload as _manifest_fingerprint_payload,
)
from scripts.synth_data.csv_writer import write_csv
from scripts.synth_data.models import (
    GENERATOR_REVISION,
    Artifact,
    CampaignRecipe,
    Event,
    Phase,
    RunRecipe,
    SamplePoint,
    SeriesGroup,
    SyntheticRunManifest,
)
from scripts.synth_data.observations import DERIVED, derive_observations, observation_aliases
from scripts.synth_data.organisms.balance import expected_closure
from scripts.synth_data.organisms.chemistry import AIR_CO2_FRACTION
from scripts.synth_data.organisms.parametric import CleanSimulation
from scripts.synth_data.organisms.registry import get_simulator
from scripts.synth_data.pathologies import apply_pathologies
from scripts.synth_data.sensors import sample_offline, sample_online
from scripts.synth_data.truth_writer import (
    sampled_cho_qp_truth,
    sampled_product_yield_truth,
    specific_rate_truth,
    volumetric_productivity_truth,
    write_truth,
)


def simulate_recipe(
    recipe: RunRecipe,
    out_dir: Path,
    *,
    campaign: str = "single_run",
    corpus_run_key: str | None = None,
    expected_run_count: int = 1,
) -> Artifact:
    """Generate one observed CSV and truth JSON sidecar."""
    clean = get_simulator(recipe.model_key)(recipe)
    groups = _series_groups(clean)
    series = _sample_series(clean, recipe, groups)
    rate_truth = specific_rate_truth(clean.rows, series)
    expected_flags = apply_pathologies(series, recipe.pathologies)
    derive_observations(series, observation_aliases(recipe.model_key))
    slug = _safe_slug(recipe.name)
    prefix = f"run_{recipe.seed}_"
    stem = slug if slug.startswith(prefix) else prefix + slug
    csv_path = out_dir / f"{stem}.csv"
    truth_path = out_dir / f"{stem}.truth.json"
    phases = clean.phases
    events = clean.events
    closure = expected_closure(
        clean.balance["element_closure"], (metric for group in groups for metric in group.metrics)
    )
    balance = {**clean.balance, "element_closure": closure, "specific_rates": rate_truth}
    if recipe.model_key == "cho_fed_batch" and (qp := sampled_cho_qp_truth(clean.rows, series)):
        balance["cho_qp"] = asdict(qp)
    product_yield = sampled_product_yield_truth(clean.rows, series, recipe.model_key)
    if product_yield is not None:
        balance["product_yield"] = product_yield
    balance["volumetric_productivity"] = volumetric_productivity_truth(
        clean, series, recipe.model_key
    )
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
        "tags": recipe.tags,
        "parameters": clean.parameters,
        "truth_metrics": clean.truth_metrics,
        "balance": balance,
        "planned_conditions": clean.planned_conditions,
        "recorded_conditions": clean.recorded_conditions,
        "signatures": clean.signatures,
        "sample_times_h": clean.sample_times_h,
        "phases": [phase.model_dump() for phase in phases],
        "events": [event.model_dump() for event in events],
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
        campaign=campaign,
        corpus_run_key=corpus_run_key or f"{campaign}:{recipe.seed}:{_safe_slug(recipe.name)}",
        expected_run_count=expected_run_count,
        phases=phases,
        events=events,
    )
    artifact = Artifact(csv_path=csv_path, truth_path=truth_path, truth=truth, manifest=manifest)
    if expected_run_count == 1:
        _finalize_manifests([artifact])
    return artifact


def simulate_campaign(
    campaign: CampaignRecipe,
    base_recipe: RunRecipe,
    out_dir: Path,
) -> list[Artifact]:
    """Generate all runs in a campaign."""
    artifacts: list[Artifact] = []
    for index, run in enumerate(campaign.runs, start=1):
        recipe_data = base_recipe.model_dump()
        recipe_data.update(run.overrides)
        recipe_data["name"] = run.name
        recipe_data["seed"] = run.seed
        recipe_data["model_key"] = run.recipe
        recipe_data["pathologies"] = [copy.deepcopy(spec) for spec in run.pathologies]
        artifacts.append(
            simulate_recipe(
                RunRecipe.model_validate(recipe_data),
                out_dir,
                campaign=campaign.name,
                corpus_run_key=run.corpus_run_key or f"{campaign.name}:{index:04d}",
                expected_run_count=len(campaign.runs),
            )
        )
    _finalize_manifests(artifacts)
    _write_manifest(out_dir / "manifest.jsonl", artifacts)
    return artifacts


def _sample_series(
    clean: CleanSimulation,
    recipe: RunRecipe,
    groups: list[SeriesGroup],
) -> dict[str, list[SamplePoint]]:
    rows = clean.rows
    if not rows:
        raise ValueError("simulator produced no rows to sample")
    series: dict[str, list[SamplePoint]] = {}
    aliases = observation_aliases(recipe.model_key)
    for group in groups:
        for metric in group.metrics:
            if metric not in rows[0]:
                raise ValueError(
                    f"series group {group.name!r} declares metric {metric!r} "
                    "not produced by the simulator"
                )
            if metric in aliases:
                continue
            if metric in DERIVED:
                plan = clean.assay_plan.get(metric, {})
                from_h = plan.get("from_h", 0.0)
                series[metric] = [
                    SamplePoint(time_h=t, value=0.0 if t >= from_h else None)
                    for t in clean.sample_times_h
                ]
            elif group.name == "process":
                series[metric] = sample_online(
                    rows,
                    metric,
                    seed=recipe.seed,
                    scale_l=recipe.scale_l,
                    interval_h=group.interval_h,
                )
            else:
                plan = clean.assay_plan.get(metric, {})
                series[metric] = sample_offline(
                    rows,
                    metric,
                    clean.sample_times_h,
                    seed=recipe.seed,
                    from_h=plan.get("from_h", 0.0),
                    every=plan.get("every"),
                )
    # A pathology targeting either name must change the same sampled assay.
    for alias, measured in aliases.items():
        series[alias] = series[measured]
    if recipe.reported_productivity_g_l_h is not None:
        assay = next(group for group in groups if group.name == "assay")
        column = "Productivity (g/L/h)"
        assay.metrics.append(column)
        series[column] = [SamplePoint(time_h=t, value=None) for t in clean.sample_times_h]
        series[column][-1].value = recipe.reported_productivity_g_l_h
    return series


def _series_groups(clean: CleanSimulation) -> list[SeriesGroup]:
    return [SeriesGroup.model_validate(group) for group in clean.series_groups]


def _manifest_entry(
    *,
    recipe: RunRecipe,
    csv_path: Path,
    truth_path: Path,
    out_dir: Path,
    campaign: str,
    corpus_run_key: str,
    expected_run_count: int,
    phases: list[Phase],
    events: list[Event],
) -> SyntheticRunManifest:
    expected_tags = [
        recipe.anomaly_profile,
        recipe.model_key,
        "golden_batch_candidate" if recipe.anomaly_profile == "normal" else "investigate",
    ]
    placeholder = "0" * 64
    manifest = SyntheticRunManifest(
        corpus_name=campaign,
        corpus_run_key=corpus_run_key,
        corpus_fingerprint=placeholder,
        entry_fingerprint=placeholder,
        expected_run_count=expected_run_count,
        campaign=campaign,
        generator_revision=GENERATOR_REVISION,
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
        csv_sha256=sha256_hex(csv_path.read_bytes()),
        truth_sha256=sha256_hex(truth_path.read_bytes()),
        expected_measurement_count=_measurement_count(csv_path),
        dry_inlet_co2_fraction=AIR_CO2_FRACTION,
        tags=recipe.tags,
        phases=phases,
        events=events,
        expected_demo_tags=expected_tags,
    )
    return manifest.model_copy(update={"entry_fingerprint": _entry_fingerprint(manifest)})


def _finalize_manifests(artifacts: list[Artifact]) -> str:
    manifests = [artifact.manifest for artifact in artifacts if artifact.manifest is not None]
    if len(manifests) != len(artifacts):
        raise ValueError("every generated artifact must have a manifest entry")
    payload = [
        _manifest_fingerprint_payload(manifest)
        for manifest in sorted(manifests, key=lambda item: item.corpus_run_key)
    ]
    corpus_fingerprint = canonical_digest(payload, ASCII_COMPACT)
    for artifact in artifacts:
        assert artifact.manifest is not None
        artifact.manifest = artifact.manifest.model_copy(
            update={"corpus_fingerprint": corpus_fingerprint}
        )
    return corpus_fingerprint


def _measurement_count(path: Path) -> int:
    parsed = CSVProcessor().parse_to_raw(str(path))
    if not parsed.get("success"):
        raise RuntimeError(f"could not inventory generated CSV {path}: {parsed.get('error')}")
    return len(parsed["raw_records"])


def _write_manifest(path: Path, artifacts: list[Artifact]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as handle:
        for artifact in artifacts:
            if artifact.manifest is not None:
                handle.write(json.dumps(artifact.manifest.model_dump(), sort_keys=True) + "\n")


def _safe_slug(value: str) -> str:
    return "".join(char.lower() if char.isalnum() else "_" for char in value).strip("_")
