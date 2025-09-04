from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import and_, String, cast
from app.db.database import get_db
from app.models.bioprocess import UploadedFile, BioprocessMeasurement
from app.models.domain import Measurement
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
    # Check file exists
    file_record = db.query(UploadedFile).filter(UploadedFile.id == file_id).first()
    if not file_record:
        raise HTTPException(404, "File not found")
    
    # Prefer new combined measurements path (filter by metadata->>'file_id')
    new_rows = db.query(Measurement).filter(
        Measurement.metadata_json['file_id'].astext == file_id
    ).order_by(
        Measurement.metadata_json['variable_name'].astext,
        Measurement.time
    ).all()

    variables_dict = {}
    unified_time = []

    if new_rows:
        # Compute base timestamp (earliest) for relative hours
        t0 = min([row.time for row in new_rows if row.time is not None])
        # Normalize to UTC if naive
        if t0.tzinfo is None:
            t0 = t0.replace(tzinfo=timezone.utc)

        time_set = set()
        for r in new_rows:
            if r.time is None or r.value_numeric is None:
                continue
            t = r.time
            if t.tzinfo is None:
                t = t.replace(tzinfo=timezone.utc)
            hours = (t - t0).total_seconds() / 3600.0
            time_set.add(hours)

            var_name = r.metadata_json.get('variable_name') if r.metadata_json else None
            disp_name = r.metadata_json.get('variable_display_name') if r.metadata_json else (var_name or '')
            unit_symbol = r.metadata_json.get('unit_symbol') if r.metadata_json else None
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
            variables_dict[var_name]['times'].append(hours)
            variables_dict[var_name]['values'].append(r.value_numeric)

        unified_time = sorted(list(time_set))
    else:
        # Fallback to legacy table for backward compatibility
        legacy_rows = db.query(BioprocessMeasurement).filter(
            BioprocessMeasurement.file_id == file_id
        ).order_by(
            BioprocessMeasurement.variable_name,
            BioprocessMeasurement.time_hours
        ).all()

        time_set = set()
        for m in legacy_rows:
            time_set.add(m.time_hours)
            if m.variable_name not in variables_dict:
                variables_dict[m.variable_name] = {
                    'variable_name': m.variable_name,
                    'variable_display_name': m.variable_display_name,
                    'unit': m.unit,
                    'times': [],
                    'values': []
                }
            variables_dict[m.variable_name]['times'].append(m.time_hours)
            variables_dict[m.variable_name]['values'].append(m.value)
        unified_time = sorted(list(time_set))

    variables = list(variables_dict.values())
    
    return BioprocessDataResponse(
        file_id=file_id,
        filename=file_record.filename,
        unified_time=unified_time,
        variables=variables,
        metadata=file_record.file_metadata or {}
    )

@router.get("/data/{file_id}/interpolated")
async def get_interpolated_data(
    file_id: str,
    max_points: int = 1000,
    db: Session = Depends(get_db)
):
    """Get data interpolated to a common time grid for visualization"""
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
