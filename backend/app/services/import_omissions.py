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


def omission_page(groups: list[dict[str, Any]], offset: int) -> list[dict[str, Any]]:
    """Bound evidence per reason while keeping totals and common markers across pages."""
    page = []
    for group in groups:
        items = group["items"]
        shown = []
        index = 0
        for item in items:
            first = item["row"]
            n = item.get("end_row", first) - first + 1
            for i in range(max(0, offset - index), min(n, offset - index + 50)):
                cell = item["cell"]
                row = first + i
                if i:
                    cell = (
                        cell.removesuffix(str(first)) + str(row)
                        if group["sheet"]
                        else cell.replace(f"R{first}C", f"R{row}C")
                    )
                shown.append(
                    dict(
                        row=row,
                        cell=cell,
                        channel=item["channel"],
                        text=item["text"],
                        time_text=item["times"][i] if "times" in item else item["time_text"],
                    )
                )
            index += n
        page.append({**group, "items": shown})
    return page
