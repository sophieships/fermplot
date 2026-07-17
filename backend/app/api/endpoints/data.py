"""Endpoints for retrieving raw and interpolated bioprocess data."""

import logging

import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from app.core.authorization import (
    require_workspace_viewer,
    scope_workspace_query,
    workspace_not_found,
)
from app.core.measurement_identity import (
    measurement_metric_identity,
    metric_code_expression,
    split_measurement_type_row,
)
from app.core.quality import parse_quality_filter, quality_matches_filter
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
    UploadedFile,
)
from app.schemas.auth import Principal
from app.schemas.bioprocess import (
    BioprocessDataResponse,
    NormalizedMeasurementPoint,
    NormalizedMeasurementsResponse,
)

logger = logging.getLogger(__name__)
router = APIRouter()


def _measurement_variable_metadata(row) -> tuple[str | None, str | None, str | None]:
    """Return public variable identity from metric type with metadata fallback."""
    identity = measurement_metric_identity(row)
    return identity.variable_name, identity.variable_display_name, identity.unit


def _build_variables_from_rows(
    rows: list,
    allowed_qualities: tuple[str, ...] | None = None,
) -> tuple[list[dict], list[float]]:
    """Build variable dicts and unified time from measurement rows."""
    variables_dict = {}
    time_set = set()

    for row in rows:
        measurement, _ = split_measurement_type_row(row)
        if not quality_matches_filter(
            getattr(measurement, "quality", "good"),
            allowed_qualities,
        ):
            continue
        if measurement.time_hours is None or measurement.value_numeric is None:
            continue
        time_set.add(measurement.time_hours)

        identity = measurement_metric_identity(row)
        if identity.used_metadata_fallback:
            logger.warning(
                "Using legacy metadata metric identity for curated measurement",
                extra={
                    "measurement_id": str(getattr(measurement, "id", "")),
                    "file_id": str(getattr(measurement, "file_id", "")),
                    "variable_name": identity.variable_name,
                },
            )
        var_name, display_name, unit = _measurement_variable_metadata(row)
        if not var_name:
            continue

        if var_name not in variables_dict:
            variables_dict[var_name] = {
                "variable_name": var_name,
                "variable_display_name": display_name or var_name,
                "unit": unit,
                "times": [],
                "values": [],
            }
        variables_dict[var_name]["times"].append(measurement.time_hours)
        variables_dict[var_name]["values"].append(measurement.value_numeric)

    return list(variables_dict.values()), sorted(time_set)


def _parse_requested_qualities(quality: str | None) -> tuple[str, ...] | None:
    """Parse a comma-separated quality filter into canonical values."""
    try:
        return parse_quality_filter(quality)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _average_duplicate_time_points(
    times: list[float],
    values: list[float | None],
) -> tuple[list[float], list[float]]:
    """Sort a time series and average values that share the same timestamp."""
    grouped_values: dict[float, list[float]] = {}

    for time_point, value in zip(times, values, strict=False):
        if value is None:
            continue
        grouped_values.setdefault(float(time_point), []).append(float(value))

    if not grouped_values:
        return [], []

    normalized_times = sorted(grouped_values)
    normalized_values = [
        float(np.mean(grouped_values[time_point])) for time_point in normalized_times
    ]
    return normalized_times, normalized_values


def _derive_time_tolerance(time_grid: list[float]) -> float:
    """Derive a conservative snapping window from the output grid spacing."""
    unique_times = sorted(set(time_grid))
    if len(unique_times) < 2:
        return 1e-9

    steps = [
        next_time - current_time
        for current_time, next_time in zip(unique_times, unique_times[1:], strict=False)
        if next_time > current_time
    ]
    if not steps:
        return 1e-9

    return min(steps) / 2


def _interpolate_single_point(
    time_grid: list[float],
    time_point: float,
    value: float,
) -> list[float | None]:
    """Snap a single measurement to the nearest compatible output point."""
    if not time_grid:
        return []

    tolerance = _derive_time_tolerance(time_grid)
    nearest_index = min(
        range(len(time_grid)),
        key=lambda index: abs(time_grid[index] - time_point),
    )

    interpolated_values: list[float | None] = [None] * len(time_grid)
    if abs(time_grid[nearest_index] - time_point) <= tolerance:
        interpolated_values[nearest_index] = value

    return interpolated_values


def _get_file_data_impl(
    file_id: str,
    db: Session,
    actor: Principal,
    allowed_qualities: tuple[str, ...] | None = None,
) -> BioprocessDataResponse:
    """Fetch raw file data for a single upload, shared by the public endpoints."""
    file_record = (
        scope_workspace_query(db.query(UploadedFile), UploadedFile.workspace_id, actor)
        .filter(UploadedFile.id == file_id)
        .first()
    )
    if not file_record:
        raise workspace_not_found("File not found")

    filters = [Measurement.file_id == file_id]
    if allowed_qualities is not None:
        filters.append(Measurement.quality.in_(allowed_qualities))

    rows = (
        scope_workspace_query(
            db.query(Measurement, MeasurementType),
            Measurement.workspace_id,
            actor,
        )
        .outerjoin(MeasurementType, Measurement.measurement_type_id == MeasurementType.id)
        .filter(*filters)
        .order_by(metric_code_expression(), Measurement.time_hours)
        .all()
    )

    variables, unified_time = _build_variables_from_rows(rows, allowed_qualities)

    return BioprocessDataResponse(
        file_id=file_id,
        filename=file_record.filename,
        unified_time=unified_time,
        variables=variables,
        metadata=file_record.upload_metadata or {},
    )


@router.get(
    "/data/normalized",
    response_model=NormalizedMeasurementsResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
async def get_normalized_data(
    request: Request,
    run_id: str = Query(...),
    quality: str | None = Query(None, description="Comma-separated quality values."),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """Return normalized rows for quality review and rule diagnostics."""
    run = (
        scope_workspace_query(db.query(Run), Run.workspace_id, actor)
        .filter(Run.id == run_id)
        .first()
    )
    if not run:
        raise workspace_not_found("Run not found")

    allowed_qualities = _parse_requested_qualities(quality)
    filters = [DataSource.run_id == run_id]
    if allowed_qualities is not None:
        filters.append(MeasurementNormalized.quality.in_(allowed_qualities))

    rows = (
        scope_workspace_query(
            db.query(
                MeasurementNormalized,
                DataSource,
                MeasurementRaw,
                MeasurementType,
                Unit,
            ),
            DataSource.workspace_id,
            actor,
        )
        .join(DataSource, MeasurementNormalized.data_source_id == DataSource.id)
        .join(MeasurementRaw, MeasurementNormalized.raw_measurement_id == MeasurementRaw.id)
        .join(MeasurementType, MeasurementNormalized.measurement_type_id == MeasurementType.id)
        .outerjoin(Unit, MeasurementNormalized.unit_id == Unit.id)
        .filter(*filters)
        .order_by(MeasurementType.code, MeasurementNormalized.time_hours)
        .all()
    )

    measurements = []
    for normalized, data_source, raw, measurement_type, unit in rows:
        if not quality_matches_filter(normalized.quality, allowed_qualities):
            continue
        measurements.append(
            NormalizedMeasurementPoint(
                id=str(normalized.id),
                run_id=str(data_source.run_id),
                data_source_id=str(normalized.data_source_id),
                raw_measurement_id=str(normalized.raw_measurement_id),
                measurement_type_id=str(normalized.measurement_type_id),
                measurement_type_version=normalized.measurement_type_version,
                variable_name=measurement_type.code,
                variable_display_name=raw.column_name,
                unit=unit.symbol if unit is not None else None,
                time_hours=normalized.time_hours,
                ts_utc=normalized.ts_utc,
                value_numeric=normalized.value_numeric,
                value_text=normalized.value_text,
                quality=normalized.quality,
                validation_flags=normalized.validation_flags,
            )
        )

    return NormalizedMeasurementsResponse(
        run_id=run_id,
        total=len(measurements),
        measurements=measurements,
    )


@router.get(
    "/data/{file_id}",
    response_model=BioprocessDataResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
async def get_file_data(
    request: Request,
    file_id: str,
    quality: str | None = Query(None, description="Comma-separated quality values."),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """Return raw time-series data and metadata for a given upload."""
    allowed_qualities = _parse_requested_qualities(quality)
    return _get_file_data_impl(
        file_id=file_id,
        db=db,
        actor=actor,
        allowed_qualities=allowed_qualities,
    )


@router.get(
    "/data/{file_id}/interpolated",
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
async def get_interpolated_data(
    request: Request,
    file_id: str,
    max_points: int = Query(1000, ge=10, le=10000),
    quality: str | None = Query(None, description="Comma-separated quality values."),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """Get data interpolated to a common time grid for visualization."""
    allowed_qualities = _parse_requested_qualities(quality)
    raw_data = _get_file_data_impl(
        file_id=file_id,
        db=db,
        actor=actor,
        allowed_qualities=allowed_qualities,
    )

    if not raw_data.unified_time:
        return {"file_id": file_id, "time_grid": [], "data": {}, "metadata": {}}

    time_min = min(raw_data.unified_time)
    time_max = max(raw_data.unified_time)

    if len(raw_data.unified_time) > max_points:
        time_grid = np.linspace(time_min, time_max, max_points).tolist()
    else:
        time_grid = raw_data.unified_time

    interpolated_data = {}
    for var in raw_data.variables:
        times, values = _average_duplicate_time_points(
            list(var.times or []),
            list(var.values or []),
        )

        if not times or not values:
            continue

        if len(times) > 1:
            interpolated_values = np.interp(time_grid, times, values)
            interpolated_data[var.variable_display_name] = interpolated_values.tolist()
        else:
            single_time, single_value = times[0], values[0]
            interpolated_data[var.variable_display_name] = _interpolate_single_point(
                time_grid,
                single_time,
                single_value,
            )

    return {
        "file_id": file_id,
        "time_grid": time_grid,
        "data": interpolated_data,
        "metadata": raw_data.metadata,
    }
