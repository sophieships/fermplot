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
        if "common" in group:
            page.append(group)
            continue
        items = group["items"]
        counts: Counter[tuple[str, str]] = Counter()
        shown = []
        index = 0
        for item in items:
            first = item["row"]
            n = item.get("end_row", first) - first + 1
            counts[item["channel"], item["text"]] += n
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
                        **({"note": item["note"]} if "note" in item else {}),
                        row=row,
                        cell=cell,
                        channel=item["channel"],
                        text=item["text"],
                        time_text=item["times"][i] if "times" in item else item["time_text"],
                    )
                )
            index += n
        common = [
            {"channel": channel, "text": text[:100], "count": count}
            for (channel, text), count in counts.most_common(10)
            if count > 1
        ]
        page.append({**group, "items": shown, "common": common})
    return page
