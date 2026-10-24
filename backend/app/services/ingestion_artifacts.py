"""Demote and restore the artifacts of incomplete ingestion."""

from sqlalchemy.orm import Session

from app.core.run_status import RunStatus
from app.models.domain import DataSource, IngestionJob, Measurement, Run, UploadedFile

RUN_INGESTION_INCOMPLETE_KEY = "ingestion_incomplete"


def _source_upload(
    db: Session, job: IngestionJob,
) -> tuple[DataSource | None, UploadedFile | None]:
    data_source = db.get(DataSource, job.data_source_id)
    uploaded_file = (
        db.get(UploadedFile, data_source.uploaded_file_id)
        if data_source is not None and data_source.uploaded_file_id is not None
        else None
    )
    return data_source, uploaded_file


def demote_empty_ingestion_artifacts(db: Session, job: IngestionJob, message: str) -> None:
    """Stop an empty ingestion from presenting as a finished upload and run."""
    data_source, uploaded_file = _source_upload(db, job)
    if data_source is None:
        return
    if uploaded_file is not None:
        uploaded_file.status = "failed"
        upload_metadata = dict(uploaded_file.upload_metadata or {})
        upload_metadata["ingestion_error"] = message
        upload_metadata["ingestion_error_code"] = job.error_detail["code"]
        uploaded_file.upload_metadata = upload_metadata

    run = db.get(Run, data_source.run_id)
    if run is None or run.status != RunStatus.COMPLETED:
        return
    curated_rows = db.query(Measurement).filter(Measurement.run_id == run.id).count()
    if curated_rows == 0:
        run.status = RunStatus.DRAFT
        run_metadata = dict(run.run_metadata) if isinstance(run.run_metadata, dict) else {}
        run_metadata[RUN_INGESTION_INCOMPLETE_KEY] = True
        run.run_metadata = run_metadata


def restore_demoted_ingestion_artifacts(db: Session, job: IngestionJob) -> None:
    """Undo a demotion once a rerun curated data for the same source."""
    data_source, uploaded_file = _source_upload(db, job)
    if data_source is None:
        return
    if uploaded_file is not None and uploaded_file.status == "failed":
        uploaded_file.status = "completed"
        upload_metadata = (
            dict(uploaded_file.upload_metadata)
            if isinstance(uploaded_file.upload_metadata, dict)
            else {}
        )
        upload_metadata.pop("ingestion_error", None)
        upload_metadata.pop("ingestion_error_code", None)
        uploaded_file.upload_metadata = upload_metadata

    run = db.get(Run, data_source.run_id)
    if run is None:
        return
    run_metadata = dict(run.run_metadata) if isinstance(run.run_metadata, dict) else {}
    if not run_metadata.pop(RUN_INGESTION_INCOMPLETE_KEY, False):
        return
    run.run_metadata = run_metadata
    if run.status == RunStatus.DRAFT:
        run.status = RunStatus.COMPLETED
