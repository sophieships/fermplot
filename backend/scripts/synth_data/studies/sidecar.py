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

from app.db.corpus.studies import (
    SIDECAR_FILENAME,
    StudiesSidecar,
    StudyDefinition,
    StudyProductivityResponse,
    StudyResponse,
)
from app.db.corpus.study_design import StudyProductivityRun
from app.schemas.run_opening_amounts import RunOpeningAmountDeclare
from scripts.synth_data.models import GENERATOR_REVISION, Artifact
from scripts.synth_data.observations import VOLUME
from scripts.synth_data.productivity import PRODUCT_ASSAYS, opening_assay_time
from scripts.synth_data.studies.definitions import STUDIES, FactorSpec, StudySpec, sidecar_study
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


def observed_productivity_run(csv_path: Path, truth: dict[str, Any]) -> StudyProductivityRun:
    """Describe the final drain and any zero declaration from exported lab records."""
    assay = PRODUCT_ASSAYS[truth["model_key"]]
    events = {event["event_type"]: event["time_hours"] for event in truth["events"]}
    start, end = events["inoculation"], events["harvest"]
    clock = {
        metric: group["time_column"]
        for group in truth["series_groups"]
        for metric in group["metrics"]
    }
    with csv_path.open(newline="") as handle:
        rows = list(csv.DictReader(handle))
    opening = opening_assay_time(
        (float(row[clock[assay.column]]) for row in rows if row[assay.column]), start, end
    )
    final_volume = next(
        (
            float(row[VOLUME])
            for row in reversed(rows)
            if row[VOLUME] and float(row[clock[VOLUME]]) <= end
        ),
        None,
    )
    if final_volume is None:
        raise ValueError(f"{csv_path.name}: no vessel volume at or before harvest")
    return StudyProductivityRun(
        harvest_hours=end,
        harvest_volume_l=final_volume,
        opening=RunOpeningAmountDeclare(species=assay.species, reason=assay.zero_reason)
        if opening is None
        else None,
    )


def _fill_recorded(
    spec: StudySpec,
    study: StudyDefinition,
    by_key: dict[str, Artifact],
    *,
    out_dir: Path | None,
    strict: bool,
) -> StudyDefinition:
    units = []
    productivity = any(
        isinstance(response, StudyProductivityResponse) for response in study.responses
    )
    for unit, unit_spec in zip(study.units, spec.units, strict=True):
        if unit.corpus_run_key is None:
            units.append(unit)
            continue
        artifact = by_key.get(unit.corpus_run_key)
        if artifact is None:
            raise ValueError(f"no generated run for {unit.corpus_run_key}")
        if productivity:
            unit = unit.model_copy(
                update={
                    "productivity": observed_productivity_run(artifact.csv_path, artifact.truth)
                }
            )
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
                        f"{truth_path} ({unit.corpus_run_key}); "
                        + "; ".join(
                            f"{factor.name}: {_factor_provenance(factor)}"
                            for factor in spec.factors
                        )
                    ),
                }
            )
        )
    return study.model_copy(update={"units": units})


def _factor_provenance(factor: FactorSpec) -> str:
    if factor.recipe_field is not None:
        return "simulated condition"
    return "assigned metadata"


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
    limits = {}
    for response in study.responses:
        if not isinstance(response, StudyResponse) or response.objective != "within_range":
            continue
        low, high = response.range_low, response.range_high
        if low is None or high is None:
            raise ValueError(f"{response.metric_code}: both response range limits are required")
        limits[response.metric_code] = (low, high)
    columns = {
        "product_concentration": "Product Concentration (g/L)",
        "viability_percent": "Viability (%)",
    }
    failures = []
    for unit in study.units:
        if unit.corpus_run_key is None:
            raise ValueError(f"{unit.label}: missing corpus run key")
        artifact = by_key[unit.corpus_run_key]
        endpoints: dict[str, tuple[float, float, int]] = {}
        with artifact.csv_path.open(newline="") as handle:
            for row in csv.DictReader(handle):
                for metric, column in columns.items():
                    if row[column] != "":
                        value = float(row[column])
                        if not math.isfinite(value):
                            raise ValueError(f"nonfinite observed endpoint in {artifact.csv_path}")
                        time_h = float(row["Time (h)"])
                        if not math.isfinite(time_h):
                            raise ValueError(f"nonfinite observed time in {artifact.csv_path}")
                        previous = endpoints.get(metric)
                        if previous is None or time_h > previous[0]:
                            endpoints[metric] = (time_h, value, 1)
                        elif time_h == previous[0]:
                            endpoints[metric] = (time_h, value, previous[2] + 1)
        if endpoints.keys() != columns.keys():
            raise ValueError(f"missing observed endpoints in {artifact.csv_path}")
        if any(count > 1 for _, _, count in endpoints.values()):
            raise ValueError(f"ambiguous observed endpoint in {artifact.csv_path}")
        if not all(low <= endpoints[metric][1] <= high for metric, (low, high) in limits.items()):
            failures.append(unit.label)
    total = len(study.units)
    return (
        f"{total - len(failures)} of {total} batches met both the titer and viability limits "
        "at their last observed titer and viability measurements. "
        + (
            f"Outside one or both limits: {', '.join(failures)}. "
            if failures
            else "No batches outside limits. "
        )
        + "B17's temperature shift ran a day late and its recorded pH reads 0.065 units "
        "high from 168 h. B21 has reduced productivity and increased death sensitivity. "
        "The four medium lots are recorded assignments; their biological properties are "
        "held at the M1 baseline."
    )
