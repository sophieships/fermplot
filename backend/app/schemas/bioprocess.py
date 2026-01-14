"""Pydantic schemas for bioprocess data responses and time series."""

from pydantic import BaseModel, Field
from typing import Optional, List, Dict, Any

class AmbiguousResolution(BaseModel):
    """Ambiguous metric resolution with selected and candidate codes."""

    selected: str
    candidates: List[str]


class ResolutionStatus(BaseModel):
    """Resolution summary for uploaded CSV columns."""

    resolved: List[str] = Field(default_factory=list)
    auto_created: List[str] = Field(default_factory=list)
    ambiguous: Dict[str, AmbiguousResolution] = Field(default_factory=dict)
    fallback: List[str] = Field(default_factory=list)


class FileUploadResponse(BaseModel):
    """Response for successful CSV upload and ingestion."""

    file_id: str
    filename: str
    status: str
    rows_processed: int
    columns_detected: List[str]
    time_ranges: Dict[str, List[float]]
    resolution_status: Optional[ResolutionStatus] = None
    skipped_measurements: List[str] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)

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
