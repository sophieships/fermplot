"""Prepare the ledger transaction for a resumable corpus load."""

from __future__ import annotations

import os
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import COMPANY_HISTORY_ID, WORKSPACES
from app.models.domain import (
    AnalysisRun,
    CorpusLoad,
    CorpusLoadItem,
    DataSource,
    Measurement,
    MeasurementChannel,
    Run,
    ScientificInputManifest,
    UploadedFile,
    Workspace,
)
from app.services.retained_storage import RetainedStorageError


def require_development_preview(workspace: Workspace, corpus_name: str) -> None:
    """Restrict in-place refresh to the seeded Company History preview in development."""
    if os.getenv("ENV") != "development":
        raise RuntimeError("Demo data commands require ENV=development")
    seed = next(seed for seed in WORKSPACES if seed.id == COMPANY_HISTORY_ID)
    if (
        corpus_name != "company_history_preview"
        or workspace.id != seed.id
        or workspace.slug != seed.slug
        or workspace.status != "active"
    ):
        raise ValueError("preview refresh requires the active Fictional Company History workspace")


def expected_measurement_total(entries: list[dict[str, Any]]) -> int | None:
    """Return the total when every manifest entry declares a measurement count."""
    total = 0
    for entry in entries:
        count: int | None = entry.get("expected_measurement_count")
        if count is None:
            return None
        total += count
    return total


def prepare_load_ledger(
    db: Session,
    *,
    workspace: Workspace,
    actor: str,
    entries: list[dict[str, Any]],
    expected_measurements: int | None,
    warnings: list[str],
    development_preview: bool,
) -> tuple[CorpusLoad | None, str | None]:
    """Stage a ledger and any preview replacement under the caller's workspace lock."""
    first = entries[0]
    ledger = db.scalar(
        select(CorpusLoad).where(
            CorpusLoad.workspace_id == workspace.id,
            CorpusLoad.corpus_name == first["corpus_name"],
        )
    )
    previous_fingerprint = None
    if ledger is not None and ledger.corpus_fingerprint != first["corpus_fingerprint"]:
        if not development_preview:
            raise RuntimeError(
                f"corpus {first['corpus_name']!r} already exists with a different fingerprint; "
                "load_demo_corpus --replace loads it into a fresh workspace"
            )
        require_development_preview(workspace, ledger.corpus_name)
        previous_fingerprint = ledger.corpus_fingerprint
        _delete_preview(db, ledger)
        ledger = None
    if ledger is None:
        ledger = CorpusLoad(
            workspace_id=workspace.id,
            corpus_name=first["corpus_name"],
            corpus_fingerprint=first["corpus_fingerprint"],
            manifest_schema_version=first["manifest_schema_version"],
            generator_revision=first["generator_revision"],
            expected_run_count=first["expected_run_count"],
            expected_measurement_count=expected_measurements,
            actor_label=actor,
            status="running",
        )
        db.add(ledger)
        db.flush()
        db.add_all(
            [
                CorpusLoadItem(
                    workspace_id=workspace.id,
                    corpus_load_id=ledger.id,
                    corpus_run_key=entry["corpus_run_key"],
                    entry_fingerprint=entry["entry_fingerprint"],
                    csv_sha256=entry["csv_sha256"],
                    truth_sha256=entry.get("truth_sha256"),
                )
                for entry in entries
            ]
        )
    elif ledger.expected_run_count != first["expected_run_count"]:
        raise RuntimeError("existing corpus ledger has a different expected run count")
    elif ledger.expected_measurement_count != expected_measurements:
        raise RuntimeError("existing corpus ledger has a different measurement inventory")
    elif development_preview and ledger.status == "completed" and not _has_missing_run(db, ledger):
        return None, None
    elif ledger.status == "running":
        warnings.append(f"took over corpus load {ledger.id} left running by {ledger.actor_label!r}")
    ledger.actor_label = actor
    ledger.status = "running"
    ledger.completed_at = None
    return ledger, previous_fingerprint


def _has_missing_run(db: Session, ledger: CorpusLoad) -> bool:
    return (
        db.scalar(
            select(CorpusLoadItem.id)
            .where(CorpusLoadItem.corpus_load_id == ledger.id, CorpusLoadItem.run_id.is_(None))
            .limit(1)
        )
        is not None
    )


def _delete_preview(db: Session, ledger: CorpusLoad) -> None:
    workspace_id = ledger.workspace_id
    created_runs = select(CorpusLoadItem.run_id).where(
        CorpusLoadItem.corpus_load_id == ledger.id,
        CorpusLoadItem.workspace_id == workspace_id,
        CorpusLoadItem.disposition == "created",
    )
    run_ids = list(
        db.scalars(
            select(Run.id)
            .where(Run.workspace_id == workspace_id, Run.id.in_(created_runs))
            .with_for_update()
        )
    )
    if (
        db.scalar(
            select(ScientificInputManifest.id)
            .where(ScientificInputManifest.run_id.in_(run_ids))
            .limit(1)
        )
        is not None
    ):
        raise RetainedStorageError("retained_evidence_pinned")

    source_uploads = select(DataSource.uploaded_file_id).where(DataSource.run_id.in_(run_ids))
    measurement_uploads = select(Measurement.file_id).where(Measurement.run_id.in_(run_ids))
    upload_ids = list(
        db.scalars(
            select(UploadedFile.id)
            .where(
                UploadedFile.workspace_id == workspace_id,
                UploadedFile.id.in_(source_uploads.union(measurement_uploads)),
            )
            .with_for_update()
        )
    )
    db.execute(delete(Measurement).where(Measurement.run_id.in_(run_ids)))
    db.execute(delete(MeasurementChannel).where(MeasurementChannel.run_id.in_(run_ids)))
    db.execute(delete(AnalysisRun).where(AnalysisRun.run_id.in_(run_ids)))
    db.execute(delete(Run).where(Run.id.in_(run_ids), Run.workspace_id == workspace_id))
    db.execute(
        delete(UploadedFile).where(
            UploadedFile.id.in_(upload_ids),
            ~select(DataSource.id).where(DataSource.uploaded_file_id == UploadedFile.id).exists(),
            ~select(Measurement.id).where(Measurement.file_id == UploadedFile.id).exists(),
        )
    )
    db.execute(delete(CorpusLoad).where(CorpusLoad.id == ledger.id))
