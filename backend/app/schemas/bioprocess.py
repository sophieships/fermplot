"""Pydantic schemas for bioprocess data responses and time series."""

from typing import Any, Optional

from pydantic import BaseModel, Field


class AmbiguousResolution(BaseModel):
    """Ambiguous metric resolution with selected and candidate codes."""

    selected: str
    candidates: list[str]


class ResolutionStatus(BaseModel):
    """Resolution summary for uploaded CSV columns."""

    resolved: list[str] = Field(default_factory=list)
    auto_created: list[str] = Field(default_factory=list)
    ambiguous: dict[str, AmbiguousResolution] = Field(default_factory=dict)
    fallback: list[str] = Field(default_factory=list)


class FileUploadResponse(BaseModel):
    """Response for CSV upload outcomes, including duplicate short-circuits."""

    file_id: Optional[str] = None
    data_source_id: str
    run_id: str
    filename: str
    status: str
    rows_processed: int
    columns_detected: list[str]
    time_ranges: dict[str, list[float]]
    resolution_status: Optional[ResolutionStatus] = None
    skipped_measurements: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    job_id: Optional[str] = None
    is_duplicate: bool = False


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
    times: list[float]
    values: list[Optional[float]]


class BioprocessDataResponse(BaseModel):
    """Response containing unified time grid and series data."""

    file_id: str
    filename: str
    unified_time: list[float]
    variables: list[TimeSeriesData]
    metadata: dict[str, Any]
