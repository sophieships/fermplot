"""Endpoints for retrieving raw and interpolated bioprocess data."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import and_, String, cast
from app.db.database import get_db
from app.models.domain import Measurement, UploadedFile
from app.schemas.bioprocess import BioprocessDataResponse, TimeSeriesData
from typing import List, Dict
from datetime import timezone
import numpy as np

router = APIRouter()

@router.get("/data/{file_id}", response_model=BioprocessDataResponse)
async def get_file_data(
    file_id: str,
    db: Session = Depends(get_db)
):
    """Return raw time-series data and metadata for a given upload.

    Args:
        file_id: The uploaded file identifier.
        db: SQLAlchemy session dependency.

    Returns:
        BioprocessDataResponse containing unified_time, variables, and metadata.

    Raises:
        HTTPException: 404 if the file record cannot be found.
    """
    # Check file exists
    file_record = db.query(UploadedFile).filter(UploadedFile.id == file_id).first()
    if not file_record:
        raise HTTPException(404, "File not found")
    
    # Prefer new combined measurements path (filter by file_id)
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

            var_name = r.measurement_metadata.get('variable_name') if r.measurement_metadata else None
            disp_name = r.measurement_metadata.get('variable_display_name') if r.measurement_metadata else (var_name or '')
            unit_symbol = r.measurement_metadata.get('unit_symbol') if r.measurement_metadata else None
            if not var_name:
                # Skip if we cannot determine variable code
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
    # No legacy fallback - all data uses new schema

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
    """Get data interpolated to a common time grid for visualization.

    Args:
        file_id: The uploaded file identifier.
        max_points: Maximum number of points in the returned time grid; downsampling
            is applied if the unified time exceeds this size.
        db: SQLAlchemy session dependency.

    Returns:
        A JSON object with:
        - file_id: The file identifier.
        - time_grid: Evenly spaced grid spanning min..max of unified_time (or the
          original unified_time if it has <= max_points).
        - data: Mapping from variable display name to list of interpolated values.
        - metadata: Original metadata from the file record.

    Notes:
        For variables with a single data point, nearest-neighbor fill is used
        with a small tolerance (~0.1 hours) and None elsewhere.
    """
    # Get raw data first
    raw_data = await get_file_data(file_id, db)
    
    # Create common time grid
    if raw_data.unified_time:
        time_min = min(raw_data.unified_time)
        time_max = max(raw_data.unified_time)
        
        # Create evenly spaced time points
        if len(raw_data.unified_time) > max_points:
            # Downsample if too many points
            time_grid = np.linspace(time_min, time_max, max_points).tolist()
        else:
            time_grid = raw_data.unified_time
        
        # Interpolate each variable to common grid
        interpolated_data = {}
        for var in raw_data.variables:
            # Access attributes from TimeSeriesData model
            times = list(var.times or [])
            values = list(var.values or [])

            # Skip variables without any points
            if len(times) == 0 or len(values) == 0:
                continue

            if len(times) > 1:
                # Linear interpolation for variables with multiple points
                interpolated_values = np.interp(
                    time_grid,
                    times,
                    values
                )
                interpolated_data[var.variable_display_name] = interpolated_values.tolist()
            elif len(times) == 1:
                # Single point - use nearest neighbor with small tolerance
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
