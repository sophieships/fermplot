"""Build a corpus run from its manifest entry, and check an existing run against one."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from sqlalchemy.orm import Session

from app.core.run_status import RunStatus
from app.db.corpus.organisms import corpus_organism
from app.kernel.refusals import CodedError
from app.models.domain import DataSource, Run, Workspace

# A run shared by two corpora (preview, then full) differs in these and is the same run.
_CORPUS_SCOPED_FIELDS = frozenset(
    {
        "manifest_schema_version",
        "corpus_name",
        "corpus_fingerprint",
        "entry_fingerprint",
        "expected_run_count",
        "campaign",
        "generator_revision",
        "csv_path",
        "truth_path",
        "expected_measurement_count",
    }
)


class CorpusEntryChangedError(CodedError, RuntimeError):
    """Raised when a run to adopt was loaded from an entry whose run fields differ."""

    code = "corpus_entry_changed"

    def __init__(self, corpus_run_key: str, fields: list[str]) -> None:
        super().__init__(
            f"changed {', '.join(fields)} under corpus key {corpus_run_key}",
            context={"corpus_run_key": corpus_run_key, "fields": fields},
        )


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
    organism_code, strain = corpus_organism(entry)
    return Run(
        id=uuid4(),
        workspace_id=workspace.id,
        name=entry["run_name"],
        description=f"Synthetic {entry['organism']} process for {entry['product']}",
        status=RunStatus.DRAFT,
        timezone=timezone_name,
        organism_code=organism_code,
        strain=strain,
        run_metadata=_run_metadata(entry),
    )


def validate_adopted_run(db: Session, run: Run, entry: dict[str, Any]) -> DataSource | None:
    """Refuse a run whose sources or run fields differ from its entry; return its assays."""
    key = entry["corpus_run_key"]
    metadata = run.run_metadata or {}
    if metadata.get("csv_sha256") != entry["csv_sha256"]:
        raise RuntimeError(f"changed CSV checksum under corpus key {key}")
    if metadata.get("truth_sha256") != entry.get("truth_sha256"):
        raise RuntimeError(f"changed truth checksum under corpus key {key}")
    sources: dict[str, list[DataSource]] = {}
    for source in db.query(DataSource).filter(DataSource.run_id == run.id):
        sources.setdefault(source.source_kind, []).append(source)
    time_series = sources.pop("timeseries", [])
    assays = sources.pop("assay", [])
    if (
        [source.checksum for source in time_series] != [entry["csv_sha256"]]
        or sources
        or len(assays) > 1
    ):
        raise RuntimeError(f"run/source checksum conflict under corpus key {key}")
    loaded_entry = (time_series[0].source_metadata or {}).get("manifest") or {}
    changed = [
        name
        for name, value in entry.items()
        if name not in _CORPUS_SCOPED_FIELDS and loaded_entry.get(name) != value
    ]
    if changed:
        raise CorpusEntryChangedError(key, changed)
    return assays[0] if assays else None
