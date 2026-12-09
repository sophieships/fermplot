"""Confirmed workspace-content reset with durable-file reconciliation."""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models.domain import (
    AnalysisResult,
    AnalysisRun,
    AssayResult,
    AuditLog,
    CommandReceipt,
    CorpusLoad,
    CorpusLoadItem,
    CurationAction,
    DataSource,
    Experiment,
    IngestionJob,
    Measurement,
    MeasurementChannel,
    MeasurementNormalized,
    MeasurementRaw,
    MetricMapping,
    ProcessPhase,
    Run,
    RunEvent,
    Sample,
    UploadedFile,
    Vessel,
    Workspace,
    WorkspaceMembership,
)
from app.services.retained_input_files import retained_relative_key
from app.services.retained_storage import (
    RetainedStorageError,
    assert_no_retained_evidence,
    retained_file_exclusion,
)
from app.services.upload_storage import resolve_upload_storage_dir
from scripts.synth_data.workspace_lock import workspace_corpus_lock


@dataclass
class ResetInventory:
    """Workspace-owned content affected by a confirmed demo reset."""

    workspace_id: UUID
    workspace_slug: str
    counts: dict[str, int]
    retained_source_ids: list[UUID]
    audit_count: int
    membership_count: int
    removed_directories: int = 0
    cleanup_errors: list[str] = field(default_factory=list)


def inventory_workspace(db: Session, workspace: Workspace) -> ResetInventory:
    """Count the workspace content and identities a reset will preserve."""
    run_ids = select(Run.id).where(Run.workspace_id == workspace.id)
    source_id_query = select(DataSource.id).where(DataSource.workspace_id == workspace.id)
    job_ids = select(IngestionJob.id).where(IngestionJob.data_source_id.in_(source_id_query))
    analysis_ids = select(AnalysisRun.id).where(AnalysisRun.workspace_id == workspace.id)
    source_ids = list(db.scalars(source_id_query))
    counts = {
        "corpus_load_items": _count(
            db,
            CorpusLoadItem,
            CorpusLoadItem.workspace_id == workspace.id,
        ),
        "corpus_loads": _count(db, CorpusLoad, CorpusLoad.workspace_id == workspace.id),
        "curation_actions": _count(
            db,
            CurationAction,
            CurationAction.workspace_id == workspace.id,
        ),
        "analysis_runs": _count(
            db,
            AnalysisRun,
            AnalysisRun.workspace_id == workspace.id,
        ),
        "analysis_results": _count(
            db,
            AnalysisResult,
            AnalysisResult.analysis_run_id.in_(analysis_ids),
        ),
        "assay_results": _count(db, AssayResult, AssayResult.run_id.in_(run_ids)),
        "samples": _count(db, Sample, Sample.run_id.in_(run_ids)),
        "process_phases": _count(
            db,
            ProcessPhase,
            ProcessPhase.run_id.in_(run_ids),
        ),
        "run_events": _count(db, RunEvent, RunEvent.run_id.in_(run_ids)),
        "measurements": _count(
            db,
            Measurement,
            Measurement.workspace_id == workspace.id,
        ),
        "measurements_normalized": _count(
            db,
            MeasurementNormalized,
            MeasurementNormalized.data_source_id.in_(source_id_query),
        ),
        "measurements_raw": _count(
            db,
            MeasurementRaw,
            MeasurementRaw.data_source_id.in_(source_id_query),
        ),
        "metric_mappings": _count(
            db,
            MetricMapping,
            MetricMapping.data_source_id.in_(source_id_query),
        ),
        "ingestion_jobs": _count(db, IngestionJob, IngestionJob.id.in_(job_ids)),
        "data_sources": len(source_ids),
        "runs": _count(db, Run, Run.workspace_id == workspace.id),
        "vessels": _count(db, Vessel, Vessel.workspace_id == workspace.id),
        "experiments": _count(
            db,
            Experiment,
            Experiment.workspace_id == workspace.id,
        ),
        "uploaded_files": _count(
            db,
            UploadedFile,
            UploadedFile.workspace_id == workspace.id,
        ),
    }
    return ResetInventory(
        workspace_id=workspace.id,
        workspace_slug=workspace.slug,
        counts=counts,
        retained_source_ids=source_ids,
        audit_count=_count(db, AuditLog, AuditLog.workspace_id == workspace.id),
        membership_count=_count(
            db,
            WorkspaceMembership,
            WorkspaceMembership.workspace_id == workspace.id,
        ),
    )


def reset_workspace(
    db: Session,
    *,
    workspace: Workspace,
    confirmation: str | None,
    dry_run: bool = False,
    storage_root: Path | None = None,
) -> ResetInventory:
    """Delete workspace content while preserving identity, access, and audit rows.

    Raises:
        RetainedStorageError: A published scientific manifest or an uncertain scalar
            reservation still pins this workspace's sources; nothing is deleted.
    """
    if dry_run:
        with workspace_corpus_lock(db, workspace.id):
            return inventory_workspace(db, workspace)
    retained_root = (storage_root or resolve_upload_storage_dir()).resolve()
    with (
        retained_file_exclusion(retained_root, whole_volume=True),
        workspace_corpus_lock(db, workspace.id),
    ):
        inventory = inventory_workspace(db, workspace)
        expected = f"RESET {workspace.slug}"
        if confirmation != expected:
            raise ValueError(f"typed confirmation must exactly equal {expected!r}")
        assert_no_retained_evidence(db, workspace_id=workspace.id)
        stored_files = _stored_files(db, inventory, retained_root)

        run_ids = select(Run.id).where(Run.workspace_id == workspace.id)
        db.execute(delete(CorpusLoadItem).where(CorpusLoadItem.workspace_id == workspace.id))
        db.execute(delete(CorpusLoad).where(CorpusLoad.workspace_id == workspace.id))
        db.execute(delete(CurationAction).where(CurationAction.workspace_id == workspace.id))
        db.execute(delete(AnalysisRun).where(AnalysisRun.workspace_id == workspace.id))
        db.execute(delete(AssayResult).where(AssayResult.run_id.in_(run_ids)))
        db.execute(delete(Measurement).where(Measurement.workspace_id == workspace.id))
        db.execute(
            delete(MeasurementChannel).where(MeasurementChannel.workspace_id == workspace.id)
        )
        db.execute(delete(Experiment).where(Experiment.workspace_id == workspace.id))
        db.execute(
            delete(CommandReceipt).where(
                CommandReceipt.workspace_id == workspace.id,
                (CommandReceipt.result_kind.in_(("experiment_move", "vessel")))
                | (CommandReceipt.operation == "run.vessel.set"),
            )
        )
        db.execute(delete(Run).where(Run.workspace_id == workspace.id))
        db.execute(delete(Vessel).where(Vessel.workspace_id == workspace.id))
        db.execute(delete(UploadedFile).where(UploadedFile.workspace_id == workspace.id))
        db.commit()

        for path in sorted(stored_files):
            try:
                path.unlink(missing_ok=True)
            except OSError as exc:
                inventory.cleanup_errors.append(f"{path}: {exc}")
        directories = {
            retained_root / str(source_id) for source_id in inventory.retained_source_ids
        }
        directories.update(_workspace_orphan_directories(retained_root, workspace.id))
        for directory in sorted(directories):
            try:
                if directory.exists():
                    shutil.rmtree(directory)
                    inventory.removed_directories += 1
            except OSError as exc:
                inventory.cleanup_errors.append(f"{directory}: {exc}")
        return inventory


def _stored_files(db: Session, inventory: ResetInventory, storage_root: Path) -> set[Path]:
    rows = db.execute(
        select(
            UploadedFile.file_path,
            UploadedFile.upload_metadata["synthetic_truth_path"].astext,
        ).where(UploadedFile.workspace_id == inventory.workspace_id)
    )
    files: set[Path] = set()
    for recorded in sorted({value for row in rows for value in row if value}):
        try:
            files.add(storage_root / retained_relative_key(recorded, storage_root=storage_root))
        except RetainedStorageError as exc:
            inventory.cleanup_errors.append(f"{recorded}: {exc}")
    return files


def _workspace_orphan_directories(storage_root: Path, workspace_id: UUID) -> set[Path]:
    if not storage_root.is_dir():
        return set()
    matches: set[Path] = set()
    for directory in storage_root.iterdir():
        if not directory.is_dir():
            continue
        identity_path = directory / ".fermplot-source.json"
        try:
            identity = json.loads(identity_path.read_text())
            identity_workspace_id = UUID(identity["workspace_id"])
            data_source_id = UUID(identity["data_source_id"])
        except (
            FileNotFoundError,
            KeyError,
            OSError,
            TypeError,
            ValueError,
            json.JSONDecodeError,
        ):
            continue
        if identity_workspace_id == workspace_id and directory.name == str(data_source_id):
            matches.add(directory)
    return matches


def _count(db: Session, model, predicate) -> int:
    return db.scalar(select(func.count()).select_from(model).where(predicate)) or 0
