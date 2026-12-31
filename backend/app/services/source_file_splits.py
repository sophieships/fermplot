"""What became of each series of a split: its run, its latest job and why it failed."""

from collections import defaultdict
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from app.core.ingestion_status import INGESTION_ACTIVE, INGESTION_FAILED
from app.kernel.refusals import NotVisible
from app.models.domain import (
    DataSource,
    IngestionJob,
    IngestionUploadDestination,
    Run,
    SourceFileSplitSeries,
    UploadedFile,
)
from app.schemas.source_file_split import (
    SourceFileSplitRead,
    SplitFailureGroupRead,
    SplitFailureRead,
    SplitRunRead,
    SplitSeriesRead,
)
from app.schemas.upload_destination import UploadDestination
from app.services.ingestion_artifacts import excel_time_rows, omitted_readings
from app.services.ingestion_failure_messages import safe_failure_message

UNCLASSIFIED_FAILURE = "ingestion_failed"


def _failure(job: IngestionJob) -> SplitFailureRead | None:
    if not INGESTION_FAILED.holds(job.status):
        return None
    detail = job.error_detail if isinstance(job.error_detail, dict) else {}
    code = str(detail.get("code") or UNCLASSIFIED_FAILURE)
    return SplitFailureRead(code=code, message=safe_failure_message(code, detail))


def split_outcome(db: Session, workspace_id: UUID, split_id: UUID) -> SourceFileSplitRead:
    """Return each series of a split with its run, latest job and failure, in row order.

    Failures are grouped by code, the most frequent first, each with its series' labels.

    Raises:
        NotVisible: When the workspace holds no split with this id.
    """
    rows = db.execute(
        select(SourceFileSplitSeries, Run, DataSource)
        .join(
            Run,
            (Run.id == SourceFileSplitSeries.run_id)
            & (Run.workspace_id == SourceFileSplitSeries.workspace_id),
        )
        .join(DataSource, DataSource.id == SourceFileSplitSeries.data_source_id)
        .where(
            SourceFileSplitSeries.receipt_id == split_id,
            SourceFileSplitSeries.workspace_id == workspace_id,
        )
        .order_by(SourceFileSplitSeries.position)
    ).all()
    if not rows:
        raise NotVisible()
    source_ids = [source.id for _, _, source in rows]
    latest = {
        job.data_source_id: job
        for job in db.scalars(
            select(IngestionJob)
            .where(IngestionJob.data_source_id.in_(source_ids))
            .ext(distinct_on(IngestionJob.data_source_id))
            .order_by(IngestionJob.data_source_id, IngestionJob.created_at.desc())
        )
    }
    intents = {
        intent.job_id: intent
        for intent in db.scalars(
            select(IngestionUploadDestination).where(
                IngestionUploadDestination.job_id.in_([split.job_id for split, _, _ in rows])
            )
        )
    }
    uploaded = db.get(UploadedFile, rows[0][2].uploaded_file_id)
    series: list[SplitSeriesRead] = []
    grouped: dict[str, list[str]] = defaultdict(list)
    for split, run, source in rows:
        job = latest[source.id]
        intent = intents.get(split.job_id)
        failure = _failure(job)
        if failure is not None:
            grouped[failure.code].append(split.series)
        series.append(
            SplitSeriesRead(
                position=split.position,
                series=split.series,
                run=SplitRunRead(id=run.id, name=run.name),
                data_source_id=source.id,
                job_id=job.id,
                status=job.status,
                destination=(
                    None
                    if intent is None
                    else UploadDestination(
                        experiment_id=intent.experiment_id, unit_id=intent.unit_id
                    )
                ),
                failure=failure,
                omitted_readings=omitted_readings(job),
            )
        )
    pairs = [pair for job in latest.values() if (pair := excel_time_rows(job))]
    return SourceFileSplitRead(
        id=split_id,
        uploaded_file_id=rows[0][2].uploaded_file_id,
        filename=uploaded.filename if uploaded is not None else rows[0][2].source_name,
        active=sum(INGESTION_ACTIVE.holds(entry.status) for entry in series),
        excel_time_rows=min(pairs, key=lambda pair: (pair[1], pair[0]), default=None),
        series=series,
        failures=[
            SplitFailureGroupRead(code=code, count=len(labels), series=labels)
            for code, labels in sorted(grouped.items(), key=lambda item: (-len(item[1]), item[0]))
        ],
    )
