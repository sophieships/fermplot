from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import and_
from app.db.database import get_db
from app.models.bioprocess import UploadedFile, BioprocessMeasurement
from app.schemas.bioprocess import BioprocessDataResponse, TimeSeriesData
from typing import List, Dict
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
    
    # Get all measurements for this file
    measurements = db.query(BioprocessMeasurement).filter(
        BioprocessMeasurement.file_id == file_id
    ).order_by(
        BioprocessMeasurement.variable_name,
        BioprocessMeasurement.time_hours
    ).all()
    
    # Group by variable
    variables_dict = {}
    unified_time_set = set()
    
    for m in measurements:
        unified_time_set.add(m.time_hours)
        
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
    
    # Convert to sorted lists
    unified_time = sorted(list(unified_time_set))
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
