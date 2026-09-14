"""Write ``studies.json`` beside ``manifest.jsonl`` after an ``alpha_studies`` generation.

``recorded`` values come from each run's truth JSON ``recorded_conditions`` (the achieved
setpoints the simulator reports). A factor without a recipe binding records its assigned
label, with provenance that distinguishes assignment from achieved conditions.
Units without a run keep ``recorded: null``.
"""

from __future__ import annotations

import csv
import json
import math
from pathlib import Path
from typing import Any

from app.db.corpus.studies import SIDECAR_FILENAME, StudiesSidecar, StudyDefinition
from scripts.synth_data.models import GENERATOR_REVISION, Artifact
from scripts.synth_data.studies.definitions import STUDIES, StudySpec, sidecar_study
from scripts.synth_data.studies.recipes import ALPHA_STUDIES_CAMPAIGN


class RecordedConditionsMissing(ValueError):
    """A bound factor's achieved value is absent from a run's truth JSON."""


def build_sidecar(
    artifacts: list[Artifact] | None = None,
    *,
    out_dir: Path | None = None,
    strict: bool = False,
) -> StudiesSidecar:
    """Render the sidecar; with artifacts, fill ``recorded`` from their truth JSON.

    ``strict`` raises when a bound factor has no achieved value in the truth (the
    simulator did not honour that recipe field); otherwise that unit keeps ``recorded: null``.
    """
    by_key: dict[str, Artifact] = {}
    for artifact in artifacts or []:
        if artifact.manifest is None:
            raise ValueError("artifacts need manifest entries to match corpus run keys")
        by_key[artifact.manifest.corpus_run_key] = artifact
    studies: list[StudyDefinition] = []
    for spec in STUDIES:
        study = sidecar_study(spec)
        if by_key:
            study = _fill_recorded(spec, study, by_key, out_dir=out_dir, strict=strict)
        if by_key and spec.key == "cho-manufacturing-campaign":
            study = study.model_copy(
                update={
                    "lifecycle": study.lifecycle.model_copy(
                        update={"conclusion": _campaign_conclusion(study, by_key)}
                    )
                }
            )
        studies.append(study)
    return StudiesSidecar(
        corpus_name=ALPHA_STUDIES_CAMPAIGN,
        generator_revision=GENERATOR_REVISION,
        studies=studies,
    )


def write_sidecar(out_dir: Path, artifacts: list[Artifact], *, strict: bool = False) -> Path:
    """Write ``studies.json`` into ``out_dir`` and return its path."""
    sidecar = build_sidecar(artifacts, out_dir=out_dir, strict=strict)
    missing = sidecar.all_run_keys() - {
        artifact.manifest.corpus_run_key for artifact in artifacts if artifact.manifest
    }
    if missing:
        raise ValueError(f"studies reference runs the campaign did not generate: {sorted(missing)}")
    path = out_dir / SIDECAR_FILENAME
    path.write_text(json.dumps(sidecar.model_dump(mode="json"), indent=2, sort_keys=True) + "\n")
    return path


def post_generation(campaign_name: str, out_dir: Path, artifacts: list[Artifact]) -> Path | None:
    """Hook for the generator CLI: write the sidecar when the campaign is ``alpha_studies``."""
    if campaign_name != ALPHA_STUDIES_CAMPAIGN:
        return None
    return write_sidecar(out_dir, artifacts)


def _fill_recorded(
    spec: StudySpec,
    study: StudyDefinition,
    by_key: dict[str, Artifact],
    *,
    out_dir: Path | None,
    strict: bool,
) -> StudyDefinition:
    units = []
    for unit, unit_spec in zip(study.units, spec.units, strict=True):
        if unit.corpus_run_key is None:
            units.append(unit)
            continue
        artifact = by_key.get(unit.corpus_run_key)
        if artifact is None:
            raise ValueError(f"no generated run for {unit.corpus_run_key}")
        try:
            recorded = _recorded_values(spec, unit_spec.planned, artifact.truth)
        except RecordedConditionsMissing:
            if strict:
                raise
            units.append(unit)
            continue
        truth_path = artifact.truth_path
        if out_dir is not None:
            try:
                truth_path = truth_path.relative_to(out_dir)
            except ValueError:
                pass
        units.append(
            unit.model_copy(
                update={
                    "recorded": recorded,
                    "recorded_provenance": (
                        f"Simulator truth {truth_path} recorded_conditions "
                        f"({unit.corpus_run_key}); "
                        + "; ".join(
                            f"{factor.name}: "
                            + (
                                "assigned metadata, not an achieved condition"
                                if factor.recipe_field is None
                                else "simulated condition"
                            )
                            for factor in spec.factors
                        )
                    ),
                }
            )
        )
    return study.model_copy(update={"units": units})


def _recorded_values(
    spec: StudySpec, planned: dict[str, Any], truth: dict[str, Any]
) -> dict[str, Any]:
    achieved = truth.get("recorded_conditions") or {}
    recorded: dict[str, Any] = {}
    for factor in spec.factors:
        if factor.name not in planned:
            continue
        if factor.recipe_field is None:
            recorded[factor.name] = planned[factor.name]
            continue
        value = achieved.get(factor.recipe_field)
        if value is None:
            value = truth.get(factor.recipe_field)
        if value is None:
            raise RecordedConditionsMissing(
                f"{truth.get('recipe')}: no achieved value for {factor.recipe_field!r}"
            )
        recorded[factor.name] = factor.recorded_value(value)
    return recorded


def _campaign_conclusion(study: StudyDefinition, by_key: dict[str, Artifact]) -> str:
    limits = {
        response.metric_code: (response.range_low, response.range_high)
        for response in study.responses
        if response.objective == "within_range"
    }
    columns = {
        "product_concentration": "Product Concentration (g/L)",
        "viability_percent": "Viability (%)",
    }
    failures = []
    for unit in study.units:
        artifact = by_key[unit.corpus_run_key]
        endpoints = {}
        with artifact.csv_path.open(newline="") as handle:
            for row in csv.DictReader(handle):
                for metric, column in columns.items():
                    if row[column] != "":
                        value = float(row[column])
                        if not math.isfinite(value):
                            raise ValueError(f"nonfinite observed endpoint in {artifact.csv_path}")
                        endpoints[metric] = value
        if endpoints.keys() != columns.keys():
            raise ValueError(f"missing observed endpoints in {artifact.csv_path}")
        if not all(low <= endpoints[metric] <= high for metric, (low, high) in limits.items()):
            failures.append(unit.label)
    total = len(study.units)
    return (
        f"{total - len(failures)} of {total} batches met both the titer and viability limits "
        "using the last nonempty values in the serialized CSV observations. "
        + (
            f"Outside one or both limits: {', '.join(failures)}. "
            if failures
            else "No batches outside limits. "
        )
        + "B17 models a 24-hour delayed temperature shift; B21 models reduced productivity "
        "and increased death sensitivity. Medium-lot labels are assigned metadata and all "
        "batches use medium M1; no biological lot effect is estimated."
    )
