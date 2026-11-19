"""Build a corpus run from its manifest entry, and check an existing run against one."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from sqlalchemy.orm import Session

from app.core.run_status import RunStatus
from app.models.domain import DataSource, Run, Workspace


def _run_metadata(entry: dict[str, Any]) -> dict[str, Any]:
    return {
        "synthetic": True,
        "manifest_schema_version": entry.get("manifest_schema_version"),
        "corpus_name": entry.get("corpus_name"),
        "corpus_run_key": entry.get("corpus_run_key"),
        "corpus_fingerprint": entry.get("corpus_fingerprint"),
        "entry_fingerprint": entry.get("entry_fingerprint"),
        "expected_run_count": entry.get("expected_run_count"),
        "csv_sha256": entry.get("csv_sha256"),
        "truth_sha256": entry.get("truth_sha256"),
        "campaign": entry.get("campaign"),
        "generator_revision": entry.get("generator_revision"),
        "program": entry.get("program"),
        "site": entry.get("site"),
        "scale_l": entry.get("scale_l"),
        "organism": entry.get("organism"),
        "product": entry.get("product"),
        "model_key": entry.get("model_key"),
        "operation_mode": entry.get("operation_mode"),
        "anomaly_profile": entry.get("anomaly_profile"),
        "seed": entry.get("seed"),
        "tags": entry.get("tags", []),
        "expected_demo_tags": entry.get("expected_demo_tags", []),
    }


def build_corpus_run(entry: dict[str, Any], timezone_name: str, workspace: Workspace) -> Run:
    """Build a corpus run from its manifest entry."""
    return Run(
        id=uuid4(),
        workspace_id=workspace.id,
        name=entry["run_name"],
        description=f"Synthetic {entry['organism']} process for {entry['product']}",
        status=RunStatus.DRAFT,
        timezone=timezone_name,
        run_metadata=_run_metadata(entry),
    )


def validate_adopted_run(db: Session, run: Run, entry: dict[str, Any]) -> DataSource | None:
    """Refuse a run whose stored sources differ from its manifest entry; return its assays."""
    key = entry["corpus_run_key"]
    metadata = run.run_metadata or {}
    if metadata.get("csv_sha256") != entry["csv_sha256"]:
        raise RuntimeError(f"changed CSV checksum under corpus key {key}")
    if metadata.get("truth_sha256") != entry.get("truth_sha256"):
        raise RuntimeError(f"changed truth checksum under corpus key {key}")
    sources: dict[str, list[DataSource]] = {}
    for source in db.query(DataSource).filter(DataSource.run_id == run.id):
        sources.setdefault(source.source_kind, []).append(source)
    time_series = [source.checksum for source in sources.pop("timeseries", [])]
    assays = sources.pop("assay", [])
    if time_series != [entry["csv_sha256"]] or sources or len(assays) > 1:
        raise RuntimeError(f"run/source checksum conflict under corpus key {key}")
    return assays[0] if assays else None
