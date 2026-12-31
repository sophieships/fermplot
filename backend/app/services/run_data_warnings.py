"""Warnings read from the completed ingestion jobs behind a run."""

from collections.abc import Sequence
from typing import Any

from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from app.auth import scope_workspace_query
from app.core.duplicate_timestamps import DUPLICATE_TIME_DETAIL_LIMIT
from app.models.domain import DataSource, IngestionJob
from app.schemas.auth import Principal
from app.schemas.runs import RunDataDuplicateTime, RunDataUnresolvedUnit, RunDataWarning


def _canonical_job_step_details(
    db: Session,
    actor: Principal,
    run_id: str,
) -> list[dict[str, Any]]:
    """Read the step details of the completed job behind each data source's rows.

    Ingestion records its per-run summaries on the job, so a warning costs one small
    payload per data source instead of an aggregate over the run's curated measurements
    on every request. Rows with no ingestion lineage contribute nothing, because
    nothing recorded a summary for them.
    """
    canonical_jobs = (
        scope_workspace_query(
            db.query(IngestionJob.step_details),
            DataSource.workspace_id,
            actor,
        )
        .join(DataSource, IngestionJob.data_source_id == DataSource.id)
        .filter(
            DataSource.removed_at.is_(None),
            DataSource.run_id == run_id,
            IngestionJob.status == "completed",
        )
        .ext(distinct_on(IngestionJob.data_source_id))
        .order_by(
            IngestionJob.data_source_id,
            IngestionJob.created_at.desc(),
            IngestionJob.id.desc(),
        )
        .all()
    )
    return [step_details or {} for (step_details,) in canonical_jobs]


def _duplicate_time_warnings(job_details: Sequence[dict[str, Any]]) -> list[RunDataWarning]:
    """Warn when curated rows of one metric share a relative time."""
    duplicate_rows = 0
    detail: list[RunDataDuplicateTime] = []
    for step_details in job_details:
        summary = (step_details.get("validate") or {}).get("duplicate_time") or {}
        duplicate_rows += summary.get("row_count") or 0
        detail.extend(RunDataDuplicateTime(**group) for group in summary.get("groups") or [])

    if not duplicate_rows:
        return []
    detail.sort(key=lambda group: (group.metric, str(group.acquisition_id or ""), group.time_hours))
    return [
        RunDataWarning(
            code="duplicate_timestamp",
            message=(
                f"{duplicate_rows} curated rows share a time with another row of the same metric"
            ),
            count=duplicate_rows,
            detail=detail[:DUPLICATE_TIME_DETAIL_LIMIT],
        )
    ]


def _unresolved_unit_warnings(job_details: Sequence[dict[str, Any]]) -> list[RunDataWarning]:
    """Warn about columns whose unit the pipeline could not use.

    A symbol that resolved to nothing and a unit on another dimension are both
    normalized with their reported unit intact and never curated, so they are absent
    from the response and would otherwise be invisible (#634, #637). Each detail entry
    carries the reason.
    """
    unresolved_rows = 0
    detail: list[RunDataUnresolvedUnit] = []
    for step_details in job_details:
        summary = (step_details.get("normalize") or {}).get("unresolved_units") or {}
        unresolved_rows += summary.get("row_count") or 0
        detail.extend(RunDataUnresolvedUnit(**column) for column in summary.get("columns") or [])

    if not unresolved_rows:
        return []
    detail.sort(key=lambda column: (column.column_name, column.reason))
    return [
        RunDataWarning(
            code="unit_unresolved",
            message=(
                f"{unresolved_rows} rows in {len(detail)} columns report a unit the "
                "pipeline could not use, and are not plotted"
            ),
            count=unresolved_rows,
            detail=detail,
        )
    ]


def run_data_warnings(db: Session, actor: Principal, run_id: str) -> list[RunDataWarning]:
    """Collect every run-level warning about the curated rows behind a data response."""
    job_details = _canonical_job_step_details(db, actor, run_id)
    warnings = _duplicate_time_warnings(job_details) + _unresolved_unit_warnings(job_details)
    omitted = sum((detail.get("result") or {}).get("omitted_readings", 0) for detail in job_details)
    if omitted:
        warnings.append(
            RunDataWarning(
                code="import_gap",
                message=f"{omitted} readings left out during import. See Data sources for details.",
                count=omitted,
            )
        )
    return warnings
