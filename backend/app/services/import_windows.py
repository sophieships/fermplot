"""Place unknown-time import omissions relative to windows on the same run clock."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.sql.selectable import Exists

from app.core.elapsed import elapsed_hours
from app.models.domain import DataSource, IngestionJob, MeasurementChannel, MeasurementType, Run
from app.services.metric_resolver import MetricResolver


def clock_gaps(db: Session, accounting: dict[str, Any]) -> dict[str, Any]:
    """Also index gaps by metric when a column had no readable rows of its own."""
    channels = accounting.get("omitted_channels", [])
    if not channels:
        return {}
    resolver = MetricResolver(db)
    intervals = accounting.get("gap_intervals", {})
    metrics = {}
    for name in channels:
        if name in accounting["records_per_channel"]:
            continue
        metric = resolver.resolve(name).metric
        if metric is not None:
            metrics[name] = metric.code
    return {
        "omitted_channels": channels,
        "omitted_metrics": sorted(set(metrics.values())),
        "clock_gaps": [
            {"channel": name, "metric": metrics.get(name), "intervals": intervals.get(name)}
            for name in channels
        ],
    }


def channel_import_gap() -> Exists:
    """Match recorded channels to their source and unplaced columns to their metric."""
    parse = IngestionJob.step_details["parse"]
    same_source = IngestionJob.id == MeasurementChannel.ingestion_job_id
    return (
        select(IngestionJob.id)
        .join(DataSource, DataSource.id == IngestionJob.data_source_id)
        .correlate(MeasurementChannel, MeasurementType)
        .where(
            DataSource.run_id == MeasurementChannel.run_id,
            DataSource.removed_at.is_(None),
            IngestionJob.status == "completed",
            (
                (same_source | parse["clock_gaps"].is_(None))
                & parse["omitted_channels"].bool_op("?")(MeasurementChannel.column_name)
            )
            | parse["omitted_metrics"].bool_op("?")(MeasurementType.code),
        )
        .exists()
    )


class ImportWindows:
    """Consult omission evidence only when the channel carries a clock warning."""

    def __init__(self, db: Session, workspace: UUID) -> None:
        self.db = db
        self.workspace = workspace
        self.cache: dict[UUID, list[dict[str, Any]]] = {}
        self.origins: dict[UUID, datetime | None] = {}

    def overlaps(
        self, run: UUID, job: UUID, name: str, metric: str, start: float | None, end: float | None
    ) -> bool:
        if start is None and end is None:
            return True
        if run not in self.cache:
            parse = IngestionJob.step_details["parse"]
            records = self.db.execute(
                select(
                    parse["clock_gaps"],
                    parse["omitted_channels"],
                    parse["omitted_metrics"],
                    Run.origin_ts_utc,
                    IngestionJob.id,
                )
                .join_from(IngestionJob, DataSource, DataSource.id == IngestionJob.data_source_id)
                .join_from(DataSource, Run, Run.id == DataSource.run_id)
                .where(
                    DataSource.run_id == run,
                    DataSource.workspace_id == self.workspace,
                    DataSource.removed_at.is_(None),
                    IngestionJob.status == "completed",
                    parse["omitted_channels"].is_not(None),
                )
            ).all()
            self.origins[run] = records[0][3] if records else None
            self.cache[run] = [
                {**gap, "job": source if gaps is not None else None}
                for gaps, channels, metrics, _, source in records
                for gap in (
                    gaps
                    if gaps is not None
                    else [
                        *({"channel": c} for c in channels),
                        *({"metric": m} for m in metrics or ()),
                    ]
                )
            ]
        for gap in self.cache[run]:
            if gap.get("metric") != metric and (
                gap.get("channel") != name or gap["job"] not in (None, job)
            ):
                continue
            intervals = gap.get("intervals")
            if not intervals:
                return True
            for left, right in intervals:
                if isinstance(left, str):
                    origin = self.origins[run]
                    if origin is None:
                        return True
                    left = elapsed_hours(datetime.fromisoformat(left), origin)
                    right = elapsed_hours(datetime.fromisoformat(right), origin)
                if (end is None or end > left) and (start is None or start < right):
                    return True
        return False
