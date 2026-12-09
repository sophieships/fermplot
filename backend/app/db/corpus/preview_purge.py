"""Remove reloadable data for the development preview under the corpus lock."""

from __future__ import annotations

import os
from collections.abc import Sequence
from itertools import batched
from pathlib import Path
from uuid import UUID

from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from app.core.job_status import JobState
from app.db.seeds.workspaces import COMPANY_HISTORY_ID, WORKSPACES
from app.kernel.system_identity import SYSTEM_PRINCIPAL_ID
from app.models.domain import (
    Acquisition,
    AnalysisRun,
    ArtifactDependency,
    AssayResult,
    CorpusLoad,
    CorpusLoadItem,
    DataSource,
    DelegatedCredentialRun,
    ExperimentCompletionScalarPin,
    ExperimentDesignUnit,
    ExperimentReferenceRun,
    ExperimentResponseResult,
    ExperimentUnitBinding,
    Job,
    Measurement,
    MeasurementChannel,
    MeasurementNormalized,
    MeasurementPointOverride,
    MeasurementRaw,
    PreviewJob,
    ProcessPhase,
    ResponseJob,
    Run,
    RunCalibration,
    RunSolution,
    RunVolumeSource,
    ScientificInputManifest,
    ScientificManifestSource,
    SourceClockAlignment,
    SourceFileBatchFile,
    UploadedFile,
    Workspace,
)
from app.services.retained_storage import (
    RetainedStorageError,
    assert_retained_paths_unpinned,
    retained_file_exclusion,
)


class PreviewDependency(RuntimeError):
    """A protected dependency prevents purging the old preview."""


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


def purge_preview(db: Session, ledger: CorpusLoad, *, storage_root: Path) -> None:
    """Stage removal of created runs and reloadable dependents after checking for blockers."""
    workspace_id = ledger.workspace_id
    require_development_preview(db.get_one(Workspace, workspace_id), ledger.corpus_name)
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
    if run_ids:
        _purge_runs(db, workspace_id, run_ids, storage_root)
    db.execute(delete(CorpusLoad).where(CorpusLoad.id == ledger.id))


def _purge_runs(db: Session, workspace_id: UUID, run_ids: list[UUID], storage_root: Path) -> None:
    sources = select(DataSource).where(
        DataSource.workspace_id == workspace_id, DataSource.run_id.in_(run_ids)
    )
    source_ids = list(db.scalars(sources.with_only_columns(DataSource.id).with_for_update()))
    upload_ids = _exclusive_uploads(db, workspace_id, run_ids, source_ids)
    _check_dependencies(db, workspace_id, run_ids, source_ids, upload_ids)
    for directories in batched(
        (storage_root / str(source) for source in source_ids), 1024, strict=False
    ):
        with retained_file_exclusion(storage_root, directories):
            try:
                assert_retained_paths_unpinned(db, storage_root=storage_root, paths=directories)
            except RetainedStorageError as exc:
                raise PreviewDependency(
                    f"{exc.code} data_sources ids={', '.join(path.name for path in directories)}"
                ) from exc

    _delete_computations(db, workspace_id, run_ids)
    # Restores can fire the acquisition cascade before the source cascade.
    for model in (AssayResult, Measurement, MeasurementChannel, ProcessPhase):
        db.execute(delete(model).where(model.run_id.in_(run_ids)))
    for model in (MeasurementNormalized, MeasurementRaw):
        db.execute(delete(model).where(model.data_source_id.in_(source_ids)))
    db.execute(delete(DataSource).where(DataSource.id.in_(source_ids)))
    db.execute(delete(Acquisition).where(Acquisition.run_id.in_(run_ids)))
    db.execute(delete(Run).where(Run.id.in_(run_ids)))
    db.execute(
        delete(UploadedFile).where(
            UploadedFile.id.in_(upload_ids),
            ~select(DataSource.id).where(DataSource.uploaded_file_id == UploadedFile.id).exists(),
            ~select(Measurement.id).where(Measurement.file_id == UploadedFile.id).exists(),
        )
    )


def _exclusive_uploads(
    db: Session, workspace_id: UUID, run_ids: list[UUID], source_ids: list[UUID]
) -> list[UUID]:
    source_uploads = select(DataSource.uploaded_file_id).where(DataSource.id.in_(source_ids))
    measurement_uploads = select(Measurement.file_id).where(Measurement.run_id.in_(run_ids))
    other_sources = select(DataSource.id).where(
        DataSource.uploaded_file_id == UploadedFile.id, DataSource.id.not_in(source_ids)
    )
    other_measurements = select(Measurement.id).where(
        Measurement.file_id == UploadedFile.id,
        or_(Measurement.run_id.is_(None), Measurement.run_id.not_in(run_ids)),
    )
    return list(
        db.scalars(
            select(UploadedFile.id)
            .where(
                UploadedFile.workspace_id == workspace_id,
                UploadedFile.id.in_(source_uploads.union(measurement_uploads)),
                ~other_sources.exists(),
                ~other_measurements.exists(),
            )
            .with_for_update()
        )
    )


def _check_dependencies(
    db: Session,
    workspace_id: UUID,
    run_ids: list[UUID],
    source_ids: list[UUID],
    upload_ids: list[UUID],
) -> None:
    run = lambda column: column.in_(run_ids)  # noqa: E731
    for model, identity, predicate in (
        (
            ArtifactDependency,
            ArtifactDependency.manifest_id,
            or_(run(ArtifactDependency.run_id), ArtifactDependency.data_source_id.in_(source_ids)),
        ),
        (ExperimentReferenceRun, ExperimentReferenceRun.id, run(ExperimentReferenceRun.run_id)),
        (
            ExperimentCompletionScalarPin,
            ExperimentCompletionScalarPin.snapshot_id,
            run(ExperimentCompletionScalarPin.run_id),
        ),
        (ScientificInputManifest, ScientificInputManifest.id, run(ScientificInputManifest.run_id)),
        (
            ScientificManifestSource,
            ScientificManifestSource.manifest_id,
            or_(
                ScientificManifestSource.data_source_id.in_(source_ids),
                ScientificManifestSource.uploaded_file_id.in_(upload_ids),
            ),
        ),
        (ExperimentDesignUnit, ExperimentDesignUnit.id, run(ExperimentDesignUnit.current_run_id)),
        (ExperimentUnitBinding, ExperimentUnitBinding.id, run(ExperimentUnitBinding.run_id)),
        (
            DelegatedCredentialRun,
            DelegatedCredentialRun.credential_id,
            run(DelegatedCredentialRun.run_id),
        ),
        (RunCalibration, RunCalibration.id, run(RunCalibration.run_id)),
        (RunSolution, RunSolution.id, run(RunSolution.run_id)),
        (
            RunVolumeSource,
            RunVolumeSource.id,
            run(RunVolumeSource.run_id) & (RunVolumeSource.principal_id != SYSTEM_PRINCIPAL_ID),
        ),
        (
            SourceClockAlignment,
            SourceClockAlignment.id,
            run(SourceClockAlignment.run_id)
            & (SourceClockAlignment.principal_id != SYSTEM_PRINCIPAL_ID),
        ),
        (
            SourceFileBatchFile,
            SourceFileBatchFile.id,
            or_(
                run(SourceFileBatchFile.run_id), SourceFileBatchFile.data_source_id.in_(source_ids)
            ),
        ),
        (
            MeasurementPointOverride,
            MeasurementPointOverride.curation_action_id,
            MeasurementPointOverride.data_source_id.in_(source_ids),
        ),
    ):
        _refuse(
            model.__tablename__,
            db.scalars(
                select(identity).where(model.workspace_id == workspace_id, predicate).distinct()
            ).all(),
        )


def _delete_computations(db: Session, workspace_id: UUID, run_ids: list[UUID]) -> None:
    previews = select(PreviewJob.id).where(
        PreviewJob.workspace_id == workspace_id, PreviewJob.run_id.in_(run_ids)
    )
    responses = select(ResponseJob.id).where(
        ResponseJob.workspace_id == workspace_id, ResponseJob.run_id.in_(run_ids)
    )
    jobs = db.execute(
        select(Job.id, Job.state, Job.backend_pid)
        .where(Job.workspace_id == workspace_id, Job.id.in_(previews.union(responses)))
        .with_for_update()
    ).all()
    _refuse(
        "active scientific jobs",
        [job.id for job in jobs if job.state == JobState.RUNNING or job.backend_pid is not None],
    )
    db.execute(delete(ExperimentResponseResult).where(ExperimentResponseResult.run_id.in_(run_ids)))
    db.execute(delete(ResponseJob).where(ResponseJob.id.in_(responses)))
    db.execute(delete(Job).where(Job.id.in_([job.id for job in jobs])))
    db.execute(delete(AnalysisRun).where(AnalysisRun.run_id.in_(run_ids)))


def _refuse(kind: str, ids: Sequence[UUID]) -> None:
    if ids:
        raise PreviewDependency(f"{kind} ids={', '.join(sorted(map(str, ids)))}")
