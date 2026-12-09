"""Read the sidecar, corpus run identities and catalog used to plan demo studies."""

import json
from pathlib import Path
from typing import Any

from app.db.corpus.loader import read_manifest
from app.db.corpus.studies import STUDIES_SCHEMA_VERSION, StudiesSidecar
from app.db.study_api import StudyApi


def load_sidecar(path: Path) -> StudiesSidecar:
    """Validate a generated ``studies.json``."""
    document = json.loads(path.read_text())
    if isinstance(document, dict):
        version = document.get("schema_version", STUDIES_SCHEMA_VERSION)
        if version != STUDIES_SCHEMA_VERSION:
            raise ValueError(
                f"{path.name} schema version mismatch: found {version!r}, "
                f"expected {STUDIES_SCHEMA_VERSION}. Regenerate from backend/ with `uv run python "
                "-m scripts.synth_data.generate --campaign alpha_studies "
                "--out generated-data/alpha_studies`."
            )
    return StudiesSidecar.model_validate(document)


def load_catalog(api: StudyApi) -> dict[str, dict[str, str]]:
    """Metric codes and unit symbols the deployment can resolve, by identity."""
    metrics = {
        row["code"]: row["id"] for row in api.page("/api/metrics?include_inactive=false", "metrics")
    }
    units = {row["symbol"]: row["id"] for row in api.request("GET", "/api/units")}
    return {"metrics": metrics, "units": units}


def manifest_run_keys(sidecar_path: Path, sidecar: StudiesSidecar) -> set[str]:
    """Every run key of the corpus manifest generated beside the sidecar."""
    entries = read_manifest(sidecar_path.parent / "manifest.jsonl")
    identity = (entries[0]["corpus_name"], entries[0]["generator_revision"])
    if identity != (sidecar.corpus_name, sidecar.generator_revision):
        raise ValueError(
            f"Manifest beside the sidecar is corpus {identity}, "
            f"not {(sidecar.corpus_name, sidecar.generator_revision)}"
        )
    keys = {entry["corpus_run_key"] for entry in entries}
    unknown = sorted(sidecar.all_run_keys() - keys)
    if unknown:
        raise ValueError(f"Sidecar run keys absent from the corpus manifest: {unknown}")
    return keys


def resolve_corpus_runs(
    api: StudyApi, sidecar: StudiesSidecar, run_keys: set[str] | None = None
) -> dict[str, dict[str, Any]]:
    """Map each run key, by default the ones the sidecar needs, to its loaded, completed run."""
    needed = sidecar.all_run_keys() if run_keys is None else run_keys
    listed = api.page(f"/api/runs?campaign={sidecar.corpus_name}", "runs")
    resolved: dict[str, dict[str, Any]] = {}
    for run in listed:
        detail = api.request("GET", f"/api/runs/{run['id']}")
        metadata = detail.get("metadata") or detail.get("run_metadata") or {}
        key = metadata.get("corpus_run_key")
        if key not in needed:
            continue
        if key in resolved:
            raise ValueError(f"Corpus run key loaded twice: {key}")
        if run["status"] != "completed":
            raise ValueError(f"Corpus run is not completed: {key} ({run['status']})")
        resolved[key] = {**run, "corpus_run_key": key}
    missing = sorted(needed - resolved.keys())
    if missing:
        raise ValueError(f"Corpus runs not loaded in this workspace: {missing}")
    return resolved
