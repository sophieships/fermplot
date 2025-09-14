"""Pydantic schemas for bioprocess data responses and time series."""

from pydantic import BaseModel, Field
from typing import Optional, List, Dict, Any
from datetime import datetime

class FileUploadResponse(BaseModel):
    """Response model for successful CSV upload and ingestion.

    Attributes:
        file_id: Server-assigned identifier for the uploaded file.
        filename: Original filename (basename) of the uploaded CSV.
        status: Processing status string (e.g., "completed").
        rows_processed: Number of CSV rows parsed.
        columns_detected: Original CSV column headers.
        time_ranges: Mapping of variable display name to ``[min_time, max_time]`` hours.
    """
    file_id: str
    filename: str
    status: str
    rows_processed: int
    columns_detected: List[str]
    time_ranges: Dict[str, List[float]]  # Variable name -> [min_time, max_time]

class MeasurementPoint(BaseModel):
    """Single measurement at a specific time.

    Attributes:
        time_hours: Time since experiment start (hours).
        variable_name: Normalized variable identifier (snake_case).
        variable_display_name: Original column header for the variable.
        value: Numeric value if available; None for missing entries.
        unit: Unit symbol if present in the header (e.g., "%", "g/L").
    """
    time_hours: float
    variable_name: str
    variable_display_name: str
    value: Optional[float]
    unit: Optional[str]

class TimeSeriesData(BaseModel):
    """Time series for a single variable.

    Attributes:
        variable_name: Normalized variable identifier (snake_case).
        variable_display_name: Original column header for the variable.
        unit: Optional unit symbol for values.
        times: Sorted list of unique time points (hours).
        values: Values aligned with ``times``; missing entries may be None.
    """
    variable_name: str
    variable_display_name: str
    unit: Optional[str]
    times: List[float]
    values: List[Optional[float]]

class BioprocessDataResponse(BaseModel):
    """Response model containing unified time grid and series data.

    Attributes:
        file_id: Uploaded file identifier.
        filename: Original filename of the uploaded CSV.
        unified_time: Sorted list of unique time points across all variables.
        variables: Per-variable time series data.
        metadata: Additional processing metadata (counts, columns, ranges).
    """
    file_id: str
    filename: str
    unified_time: List[float]  # All unique time points
    variables: List[TimeSeriesData]  # Each variable's time series
    metadata: Dict[str, Any]
