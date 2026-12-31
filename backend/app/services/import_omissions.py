"""Read omissions from the published ingestion generation of each selected source."""

from collections.abc import Iterable
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.ingestion_status import IngestionJobStatus
from app.models.domain import IngestionJob


def import_omissions(db: Session, sources: Iterable[UUID]) -> dict[UUID, list[dict[str, Any]]]:
    ids = set(sources)
    if not ids:
        return {}
    report = IngestionJob.step_details["parse"]["omissions"]
    return {
        source: groups
        for source, groups in db.execute(
            select(IngestionJob.data_source_id, report).where(
                IngestionJob.data_source_id.in_(ids),
                IngestionJob.status == IngestionJobStatus.COMPLETED,
                report.is_not(None),
            )
        )
    }
