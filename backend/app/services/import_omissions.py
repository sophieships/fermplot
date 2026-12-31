"""Read omissions from the published ingestion generation of each selected source."""

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.ingestion_status import IngestionJobStatus
from app.models.domain import IngestionJob


@dataclass(frozen=True)
class ImportReport:
    omissions: list[dict[str, Any]]
    clock: dict[str, Any] | None


def import_reports(db: Session, sources: Iterable[UUID]) -> dict[UUID, ImportReport]:
    ids = set(sources)
    if not ids:
        return {}
    report = func.coalesce(
        IngestionJob.step_details["parse"]["omissions"],
        IngestionJob.step_details["assay_ingest"]["omissions"],
    )
    clock = IngestionJob.step_details["parse"]["clock_review"]
    return {
        source: ImportReport(groups or [], correction)
        for source, groups, correction in db.execute(
            select(IngestionJob.data_source_id, report, clock).where(
                IngestionJob.data_source_id.in_(ids),
                IngestionJob.status == IngestionJobStatus.COMPLETED,
                report.is_not(None) | clock.is_not(None),
            )
        )
    }


def omission_page(groups: list[dict[str, Any]], offset: int) -> list[dict[str, Any]]:
    """Bound evidence per reason while keeping totals and common markers across pages."""
    page = []
    for group in groups:
        items = group["items"]
        counts = Counter((item["channel"], item["text"]) for item in items)
        common = [
            {"channel": channel, "text": text[:100], "count": count}
            for (channel, text), count in counts.most_common(10)
            if count > 1
        ]
        page.append({**group, "items": items[offset : offset + 50], "common": common})
    return page
