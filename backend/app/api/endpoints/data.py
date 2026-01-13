"""Endpoints for retrieving raw and interpolated bioprocess data."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from app.db.database import get_db
from app.models.domain import Measurement, UploadedFile
from app.schemas.bioprocess import BioprocessDataResponse
import numpy as np

router = APIRouter()

@router.get("/data/{file_id}", response_model=BioprocessDataResponse)
async def get_file_data(
    file_id: str,
    db: Session = Depends(get_db)
):
    """Return raw time-series data and metadata for a given upload."""
    file_record = db.query(UploadedFile).filter(UploadedFile.id == file_id).first()
    if not file_record:
        raise HTTPException(404, "File not found")

    new_rows = db.query(Measurement).filter(
        Measurement.file_id == file_id
    ).order_by(
        Measurement.measurement_metadata['variable_name'].astext,
        Measurement.time_hours
    ).all()

    variables_dict = {}
    unified_time = []

    if new_rows:
        time_set = set()
        for r in new_rows:
            if r.time_hours is None or r.value_numeric is None:
                continue
            time_set.add(r.time_hours)

            meta = r.measurement_metadata or {}
            var_name = meta.get('variable_name')
            disp_name = meta.get('variable_display_name') or var_name or ''
            unit_symbol = meta.get('unit_symbol')
            if not var_name:
                continue
            if var_name not in variables_dict:
                variables_dict[var_name] = {
                    'variable_name': var_name,
                    'variable_display_name': disp_name,
                    'unit': unit_symbol,
                    'times': [],
                    'values': []
                }
            variables_dict[var_name]['times'].append(r.time_hours)
            variables_dict[var_name]['values'].append(r.value_numeric)

        unified_time = sorted(list(time_set))

    variables = list(variables_dict.values())

    return BioprocessDataResponse(
        file_id=file_id,
        filename=file_record.filename,
        unified_time=unified_time,
        variables=variables,
        metadata=file_record.upload_metadata or {}
    )

@router.get("/data/{file_id}/interpolated")
async def get_interpolated_data(
    file_id: str,
    max_points: int = 1000,
    db: Session = Depends(get_db)
):
    """Get data interpolated to a common time grid for visualization."""
    raw_data = await get_file_data(file_id, db)

    if raw_data.unified_time:
        time_min = min(raw_data.unified_time)
        time_max = max(raw_data.unified_time)

        if len(raw_data.unified_time) > max_points:
            time_grid = np.linspace(time_min, time_max, max_points).tolist()
        else:
            time_grid = raw_data.unified_time

        interpolated_data = {}
        for var in raw_data.variables:
            times = list(var.times or [])
            values = list(var.values or [])

            if len(times) == 0 or len(values) == 0:
                continue

            if len(times) > 1:
                interpolated_values = np.interp(
                    time_grid,
                    times,
                    values
                )
                interpolated_data[var.variable_display_name] = interpolated_values.tolist()
            elif len(times) == 1:
                # Single point: nearest neighbor with ~0.1h tolerance, None elsewhere
                single_time = times[0]
                single_value = values[0]
                interpolated_data[var.variable_display_name] = [
                    single_value if abs(t - single_time) < 0.1 else None
                    for t in time_grid
                ]

        return {
            'file_id': file_id,
            'time_grid': time_grid,
            'data': interpolated_data,
            'metadata': raw_data.metadata
        }

    return {
        'file_id': file_id,
        'time_grid': [],
        'data': {},
        'metadata': {}
    }
