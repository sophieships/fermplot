"""Structured diagnostics shared by run comparison and series reads."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.authorization import scope_workspace_query
from app.models.domain import DataSource, MeasurementChannel, MetricMapping
from app.schemas.auth import Principal
from app.services.audit_snapshots import AnalysisWarningCode, JsonValue, analysis_warning_snapshot


@dataclass(frozen=True)
class SeriesDiagnostic:
    """One structured selection or compatibility fact about the prepared series."""

    code: str
    message: str
    detail: Mapping[str, JsonValue]


def series_diagnostic(
    code: AnalysisWarningCode, message: str, **detail: JsonValue
) -> SeriesDiagnostic:
    """Build a diagnostic with the shared warning fields."""
    return SeriesDiagnostic(**analysis_warning_snapshot(code=code, message=message, detail=detail))


def no_curated_measurement_diagnostics(
    db: Session,
    actor: Principal,
    *,
    run_ids: Sequence[str],
    runs_with_points: set[str],
) -> list[SeriesDiagnostic]:
    """Report every selected run that holds no curated measurements at all.

    Counts the points of the run's channel rows, not the filtered result, so "never
    ingested" and "filters dropped every point" stay distinguishable.
    """
    candidates = [run_id for run_id in run_ids if run_id not in runs_with_points]
    if not candidates:
        return []

    curated_counts = {
        str(run_id): count
        for run_id, count in scope_workspace_query(
            db.query(MeasurementChannel.run_id, func.sum(MeasurementChannel.point_count)),
            MeasurementChannel.workspace_id,
            actor,
        )
        .filter(MeasurementChannel.run_id.in_(candidates))
        .group_by(MeasurementChannel.run_id)
        .all()
    }
    empty_run_ids = [run_id for run_id in candidates if curated_counts.get(run_id, 0) == 0]
    if not empty_run_ids:
        return []

    unresolved_by_run = {
        str(run_id): count
        for run_id, count in db.query(DataSource.run_id, func.count(MetricMapping.id))
        .join(MetricMapping, MetricMapping.data_source_id == DataSource.id)
        .filter(
            DataSource.run_id.in_(empty_run_ids),
            MetricMapping.measurement_type_id.is_(None),
            MetricMapping.ignore_reason.is_(None),
        )
        .group_by(DataSource.run_id)
        .all()
    }

    return [
        series_diagnostic(
            AnalysisWarningCode.NO_CURATED_MEASUREMENTS,
            f"Run '{run_id}' has no curated measurements; its upload produced no mapped columns.",
            run_id=run_id,
            unresolved_mapping_count=unresolved_by_run.get(run_id, 0),
        )
        for run_id in empty_run_ids
    ]
