"""Structured diagnostics shared by run comparison and series reads."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.auth import scope_workspace_query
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
            DataSource.removed_at.is_(None),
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


COMPATIBILITY_CODES = frozenset(
    {
        AnalysisWarningCode.UNIT_MISMATCH,
        AnalysisWarningCode.UNSAFE_CONVERSION,
        AnalysisWarningCode.METHOD_MISMATCH,
        AnalysisWarningCode.BASIS_MISMATCH,
    }
)


def compatibility_diagnostics(
    requested_unit: str | None,
    display_names: Mapping[str, str],
    units: Mapping[str, set[str]],
    methods: Mapping[str, set[str]],
    bases: Mapping[str, set[str]],
) -> list[SeriesDiagnostic]:
    """Report each metric whose eligible series disagree on unit, method or reporting basis."""
    diagnostics: list[SeriesDiagnostic] = []
    for variable_name in sorted(display_names):
        metric_units = units.get(variable_name, set())
        if len(metric_units) > 1:
            diagnostics.append(
                series_diagnostic(
                    AnalysisWarningCode.UNIT_MISMATCH,
                    f"Metric '{variable_name}' has multiple units; "
                    "values are returned without conversion.",
                    variable_name=variable_name,
                    units=sorted(metric_units),
                )
            )
        if requested_unit is not None and (not metric_units or requested_unit not in metric_units):
            diagnostics.append(
                series_diagnostic(
                    AnalysisWarningCode.UNSAFE_CONVERSION,
                    f"Metric '{variable_name}' was requested as "
                    f"'{requested_unit}' but conversion is not automatic.",
                    variable_name=variable_name,
                    requested_unit=requested_unit,
                    units=sorted(metric_units),
                )
            )
    diagnostics.extend(
        series_diagnostic(
            AnalysisWarningCode.METHOD_MISMATCH,
            f"Metric '{variable_name}' has multiple methods.",
            variable_name=variable_name,
            methods=sorted(values),
        )
        for variable_name, values in sorted(methods.items())
        if len(values) > 1
    )
    diagnostics.extend(
        series_diagnostic(
            AnalysisWarningCode.BASIS_MISMATCH,
            f"Metric '{variable_name}' has multiple reporting bases.",
            variable_name=variable_name,
            bases=sorted(values),
        )
        for variable_name, values in sorted(bases.items())
        if len(values) > 1
    )
    return diagnostics
