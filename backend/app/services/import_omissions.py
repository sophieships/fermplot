"""Read omissions from the published ingestion generation of each selected source."""

from collections import Counter
from collections.abc import Iterable
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.ingestion_status import IngestionJobStatus
from app.models.domain import IngestionJob


def import_omissions(db: Session, sources: Iterable[UUID]) -> dict[UUID, list[dict[str, Any]]]:
    ids = set(sources)
    if not ids:
        return {}
    report = func.coalesce(
        IngestionJob.step_details["parse"]["omissions"],
        IngestionJob.step_details["assay_ingest"]["omissions"],
    )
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
