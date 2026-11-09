"""Endpoint for reviewing a run's normalized measurements."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from app.core.authorization import (
    parse_id_or_not_found,
    require_workspace_viewer,
    scope_workspace_query,
    workspace_not_found,
)
from app.core.quality import (
    classify_reading,
    missing_reading_sql,
    parse_quality_filter,
    quality_matches_filter,
)
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db
from app.models.domain import (
    DataSource,
    Measurement,
    MeasurementNormalized,
    MeasurementRaw,
    MeasurementType,
    Run,
    Unit,
)
from app.schemas.auth import Principal
from app.schemas.bioprocess import (
    NormalizedMeasurementPoint,
    NormalizedMeasurementsResponse,
)

router = APIRouter()


def _parse_requested_qualities(quality: str | None) -> tuple[str, ...] | None:
    """Parse a comma-separated quality filter into canonical values."""
    try:
        return parse_quality_filter(quality)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def curation_rows_query(db: Session, actor: Principal, run_id: str):
    """Return the visible run's normalized rows with a reading time, each beside its curated id.

    A row is curatable when its curated id is not null. Raises the generic not-found
    refusal when the run is not visible to the actor.
    """
    run_uuid = parse_id_or_not_found(run_id)
    run = (
        scope_workspace_query(db.query(Run), Run.workspace_id, actor)
        .filter(Run.id == run_uuid)
        .first()
    )
    if not run:
        raise workspace_not_found()

    return (
        scope_workspace_query(
            db.query(
                MeasurementNormalized,
                DataSource,
                MeasurementRaw,
                MeasurementType,
                Unit,
                Measurement.id,
            ).select_from(MeasurementNormalized),
            DataSource.workspace_id,
            actor,
        )
        .join(DataSource, MeasurementNormalized.data_source_id == DataSource.id)
        .join(MeasurementRaw, MeasurementNormalized.raw_measurement_id == MeasurementRaw.id)
        .join(MeasurementType, MeasurementNormalized.measurement_type_id == MeasurementType.id)
        .outerjoin(Unit, MeasurementNormalized.unit_id == Unit.id)
        .outerjoin(Measurement, Measurement.normalized_measurement_id == MeasurementNormalized.id)
        .filter(
            DataSource.run_id == run_uuid,
            ~missing_reading_sql(MeasurementNormalized.time_hours),
        )
    )


@router.get(
    "/data/normalized",
    response_model=NormalizedMeasurementsResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_normalized_data(
    request: Request,
    run_id: str = Query(...),
    quality: str | None = Query(None, description="Comma-separated quality values."),
    measurement_type_id: UUID | None = Query(None),
    start_hours: float | None = Query(None, allow_inf_nan=False),
    end_hours: float | None = Query(None, allow_inf_nan=False),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """Return normalized rows for quality review and diagnostics, each beside its curated row.

    The quality filter applies to the normalized quality. The metric and the inclusive
    hour bounds, when given, narrow the rows in SQL.
    """
    allowed_qualities = _parse_requested_qualities(quality)
    filters = []
    if allowed_qualities is not None:
        filters.append(MeasurementNormalized.quality.in_(allowed_qualities))
    if measurement_type_id is not None:
        filters.append(MeasurementNormalized.measurement_type_id == measurement_type_id)
    if start_hours is not None:
        filters.append(MeasurementNormalized.time_hours >= start_hours)
    if end_hours is not None:
        filters.append(MeasurementNormalized.time_hours <= end_hours)

    rows = (
        curation_rows_query(db, actor, run_id)
        .add_columns(Measurement.value_numeric, Measurement.quality)
        .filter(*filters)
        .order_by(MeasurementType.code, MeasurementNormalized.time_hours)
        .all()
    )

    measurements = []
    for (
        normalized,
        data_source,
        raw,
        measurement_type,
        unit,
        measurement_id,
        curated_value_numeric,
        curated_quality,
    ) in rows:
        if not quality_matches_filter(normalized.quality, allowed_qualities):
            continue
        measurements.append(
            NormalizedMeasurementPoint(
                id=str(normalized.id),
                measurement_id=str(measurement_id) if measurement_id is not None else None,
                run_id=str(data_source.run_id),
                data_source_id=str(normalized.data_source_id),
                raw_measurement_id=str(normalized.raw_measurement_id),
                measurement_type_id=str(normalized.measurement_type_id),
                measurement_type_version=normalized.measurement_type_version,
                variable_name=measurement_type.code,
                variable_display_name=raw.column_name,
                unit=unit.symbol if unit is not None else None,
                unit_resolution=normalized.unit_resolution,
                normalization_metadata=normalized.norm_metadata,
                time_hours=normalized.time_hours,
                ts_utc=normalized.ts_utc,
                value_numeric=(
                    normalized.value_numeric
                    if classify_reading(normalized.value_numeric) != "missing"
                    else None
                ),
                value_text=normalized.value_text,
                quality=normalized.quality,
                validation_flags=normalized.validation_flags,
                curated_value_numeric=(
                    curated_value_numeric
                    if classify_reading(curated_value_numeric) != "missing"
                    else None
                ),
                curated_quality=curated_quality,
            )
        )

    return NormalizedMeasurementsResponse(
        run_id=run_id,
        total=len(measurements),
        measurements=measurements,
    )
