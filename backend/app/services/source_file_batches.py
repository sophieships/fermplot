"""What became of each file of a batch: its run, its latest job and why it stopped."""

from collections import Counter
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from app.core.ingestion_status import INGESTION_ACTIVE, INGESTION_FAILED
from app.kernel.refusals import NotVisible
from app.models.domain import (
    BatchFileOutcome,
    DataSource,
    IngestionJob,
    Run,
    SourceFileBatchFile,
)
from app.schemas.source_file_batches import (
    BatchFileRead,
    BatchFileStatus,
    BatchReasonDetailRead,
    BatchReasonRead,
    SourceFileBatchRead,
)
from app.schemas.source_file_split import SplitRunRead
from app.schemas.upload_destination import UploadDestination
from app.services.ingestion_artifacts import excel_time_rows, omitted_readings
from app.services.ingestion_failure_messages import safe_failure_message

UNCLASSIFIED_FAILURE = "ingestion_failed"


def _job_reason(job: IngestionJob) -> BatchReasonDetailRead:
    detail = job.error_detail if isinstance(job.error_detail, dict) else {}
    code = str(detail.get("code") or UNCLASSIFIED_FAILURE)
    row, column, cell = detail.get("row"), detail.get("column"), detail.get("cell")
    return BatchReasonDetailRead(
        code=code,
        message=safe_failure_message(code, detail),
        row=row if isinstance(row, int) else None,
        column=None if column is None else str(column),
        cell=None if cell is None else str(cell),
    )


def _status(
    file: SourceFileBatchFile, job: IngestionJob | None
) -> tuple[BatchFileStatus, BatchReasonDetailRead | None]:
    if file.outcome is None:
        return "pending", None
    if file.code is not None:
        skipped = file.outcome == BatchFileOutcome.SKIPPED
        status: BatchFileStatus = "skipped" if skipped else "failed"
        return status, BatchReasonDetailRead(
            code=file.code, message=None, row=None, column=None, cell=None
        )
    if job is None or INGESTION_ACTIVE.holds(job.status):
        return "ingesting", None
    if INGESTION_FAILED.holds(job.status):
        return "failed", _job_reason(job)
    return "ingested", None


def batch_outcome(db: Session, workspace_id: UUID, batch_id: UUID) -> SourceFileBatchRead:
    """Return each file of a batch in row order with its status, run, latest job and reason.

    A file is pending until its upload command runs; it then ingests, is ingested or
    fails, unless the batch skipped it as a duplicate. Reasons are grouped by status and
    code, the most frequent first.

    Raises:
        NotVisible: When the workspace holds no batch with this id.
    """
    rows = db.execute(
        select(SourceFileBatchFile, Run)
        .outerjoin(DataSource, DataSource.id == SourceFileBatchFile.data_source_id)
        .outerjoin(Run, Run.id == DataSource.run_id)
        .where(
            SourceFileBatchFile.receipt_id == batch_id,
            SourceFileBatchFile.workspace_id == workspace_id,
        )
        .order_by(SourceFileBatchFile.position)
    ).all()
    if not rows:
        raise NotVisible()
    source_ids = [file.data_source_id for file, _ in rows if file.data_source_id is not None]
    latest = {
        job.data_source_id: job
        for job in db.scalars(
            select(IngestionJob)
            .where(IngestionJob.data_source_id.in_(source_ids))
            .ext(distinct_on(IngestionJob.data_source_id))
            .order_by(IngestionJob.data_source_id, IngestionJob.created_at.desc())
        )
    }
    files: list[BatchFileRead] = []
    counts: Counter[BatchFileStatus] = Counter()
    reasons: Counter[tuple[str, str]] = Counter()
    for file, run in rows:
        job = latest.get(file.data_source_id)
        status, reason = _status(file, job)
        counts[status] += 1
        if reason is not None:
            reasons[(status, reason.code)] += 1
        files.append(
            BatchFileRead(
                position=file.position,
                source_file_id=file.source_file_id,
                filename=file.filename,
                run_id=file.run_id,
                destination=(
                    None
                    if file.experiment_id is None or file.unit_id is None
                    else UploadDestination(experiment_id=file.experiment_id, unit_id=file.unit_id)
                ),
                new_run_name=file.new_run_name,
                timezone=file.timezone,
                status=status,
                run=None if run is None else SplitRunRead(id=run.id, name=run.name),
                job_id=file.job_id,
                reason=reason,
                omitted_readings=omitted_readings(job),
                excel_time_rows=excel_time_rows(job) if status == "ingested" else None,
            )
        )
    return SourceFileBatchRead(
        id=batch_id,
        source_profile_revision_id=rows[0][0].source_profile_revision_id,
        pending=counts["pending"],
        ingesting=counts["ingesting"],
        ingested=counts["ingested"],
        failed=counts["failed"],
        skipped=counts["skipped"],
        reasons=[
            BatchReasonRead.model_validate({"status": status, "code": code, "count": count})
            for (status, code), count in sorted(
                reasons.items(), key=lambda item: (-item[1], item[0])
            )
        ],
        files=files,
    )
