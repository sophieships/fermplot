"""Complete the upload and run after ingestion result publication."""

from sqlalchemy.orm import Session

from app.core.run_status import RunStatus
from app.models.domain import Run, UploadedFile
from app.services.audit_context import AuditContext
from app.services.run_status_moves import publish_run_status


def complete_ingestion_artifacts(
    db: Session,
    run: Run,
    uploaded_file: UploadedFile | None,
    existing_metadata: dict,
    rows_processed: int,
    result: dict,
    resolution_status: dict,
    ctx: AuditContext,
) -> None:
    """Publish completed upload metadata and promote a draft run."""
    if uploaded_file is not None:
        uploaded_file.status = "completed"
        # A transient failure records its cause on an upload it leaves in
        # `processing`, and `GET /data/{file_id}` returns this metadata whole.
        existing_metadata.pop("ingestion_error", None)
        existing_metadata.pop("ingestion_error_code", None)
        uploaded_file.upload_metadata = {
            **existing_metadata,
            "total_rows": rows_processed,
            "original_columns": result["columns_detected"],
            "time_ranges": result["time_ranges"],
            "resolution_status": resolution_status,
        }
    db.flush()
    publish_run_status(db, run, ctx, source=RunStatus.DRAFT, target=RunStatus.COMPLETED)
