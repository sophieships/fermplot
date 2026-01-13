"""Pydantic schemas for bioprocess data responses and time series."""

from pydantic import BaseModel
from typing import Optional, List, Dict, Any

class FileUploadResponse(BaseModel):
    """Response for successful CSV upload and ingestion."""

    file_id: str
    filename: str
    status: str
    rows_processed: int
    columns_detected: List[str]
    time_ranges: Dict[str, List[float]]

class MeasurementPoint(BaseModel):
    """Single measurement at a specific time."""

    time_hours: float
    variable_name: str
    variable_display_name: str
    value: Optional[float]
    unit: Optional[str]

class TimeSeriesData(BaseModel):
    """Time series data for a single variable."""

    variable_name: str
    variable_display_name: str
    unit: Optional[str]
    times: List[float]
    values: List[Optional[float]]

class BioprocessDataResponse(BaseModel):
    """Response containing unified time grid and series data."""

    file_id: str
    filename: str
    unified_time: List[float]
    variables: List[TimeSeriesData]
    metadata: Dict[str, Any]
