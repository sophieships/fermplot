"""Endpoints for retrieving raw and interpolated bioprocess data."""

import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from app.core.auth import require_auth
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db
from app.models.domain import Measurement, UploadedFile
from app.schemas.auth import Principal
from app.schemas.bioprocess import BioprocessDataResponse

router = APIRouter()


def _build_variables_from_rows(rows: list) -> tuple[list[dict], list[float]]:
    """Build variable dicts and unified time from measurement rows."""
    variables_dict = {}
    time_set = set()

    for r in rows:
        if r.time_hours is None or r.value_numeric is None:
            continue
        time_set.add(r.time_hours)

        meta = r.measurement_metadata or {}
        var_name = meta.get('variable_name')
        if not var_name:
            continue

        if var_name not in variables_dict:
            variables_dict[var_name] = {
                'variable_name': var_name,
                'variable_display_name': meta.get('variable_display_name') or var_name,
                'unit': meta.get('unit_symbol'),
                'times': [],
                'values': []
            }
        variables_dict[var_name]['times'].append(r.time_hours)
        variables_dict[var_name]['values'].append(r.value_numeric)

    return list(variables_dict.values()), sorted(time_set)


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
        float(np.mean(grouped_values[time_point]))
        for time_point in normalized_times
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


async def _get_file_data_impl(
    file_id: str,
    db: Session,
) -> BioprocessDataResponse:
    """Internal helper to fetch raw file data (no rate limit decorator)."""
    file_record = db.query(UploadedFile).filter(UploadedFile.id == file_id).first()
    if not file_record:
        raise HTTPException(404, "File not found")

    rows = db.query(Measurement).filter(
        Measurement.file_id == file_id
    ).order_by(
        Measurement.measurement_metadata['variable_name'].astext,
        Measurement.time_hours
    ).all()

    variables, unified_time = _build_variables_from_rows(rows)

    return BioprocessDataResponse(
        file_id=file_id,
        filename=file_record.filename,
        unified_time=unified_time,
        variables=variables,
        metadata=file_record.upload_metadata or {}
    )


@router.get("/data/{file_id}", response_model=BioprocessDataResponse)
@limiter.limit(DATA_LIMIT)
async def get_file_data(
    request: Request,
    file_id: str,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Return raw time-series data and metadata for a given upload."""
    return await _get_file_data_impl(file_id=file_id, db=db)


@router.get("/data/{file_id}/interpolated")
@limiter.limit(DATA_LIMIT)
async def get_interpolated_data(
    request: Request,
    file_id: str,
    max_points: int = Query(1000, ge=10, le=10000),
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Get data interpolated to a common time grid for visualization."""
    raw_data = await _get_file_data_impl(file_id=file_id, db=db)

    if not raw_data.unified_time:
        return {
            'file_id': file_id,
            'time_grid': [],
            'data': {},
            'metadata': {}
        }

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
        'file_id': file_id,
        'time_grid': time_grid,
        'data': interpolated_data,
        'metadata': raw_data.metadata
    }
