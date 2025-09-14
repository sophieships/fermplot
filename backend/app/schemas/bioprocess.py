"""Pydantic schemas for bioprocess data responses and time series."""

from pydantic import BaseModel, Field
from typing import Optional, List, Dict, Any
from datetime import datetime

class FileUploadResponse(BaseModel):
    """Response model for successful CSV upload and ingestion."""
    file_id: str
    filename: str
    status: str
    rows_processed: int
    columns_detected: List[str]
    time_ranges: Dict[str, List[float]]  # Variable name -> [min_time, max_time]

class MeasurementPoint(BaseModel):
    """Single measurement at a specific time."""
    time_hours: float
    variable_name: str
    variable_display_name: str
    value: Optional[float]
    unit: Optional[str]

class TimeSeriesData(BaseModel):
    """Time series for a single variable."""
    variable_name: str
    variable_display_name: str
    unit: Optional[str]
    times: List[float]
    values: List[Optional[float]]

class BioprocessDataResponse(BaseModel):
    """Response model containing unified time grid and series data."""
    file_id: str
    filename: str
    unified_time: List[float]  # All unique time points
    variables: List[TimeSeriesData]  # Each variable's time series
    metadata: Dict[str, Any]
