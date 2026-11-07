"""Pydantic schemas for bioprocess data responses and time series."""

from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from app.core.ingestion_status import IngestionJobStatus, UploadedFileStatus
from app.core.quality import MeasurementQuality
from app.models.domain import UnitResolutionState
from app.schemas.runs import FiniteFloat
from app.services.run_data_revisions import DataRevision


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
    unresolved: list[str] = Field(default_factory=list)


class SourceInterpretationResponse(BaseModel):
    """Immutable parser choices applied to an uploaded source."""

    kind: Literal["timeseries", "assay"]
    timezone: Optional[str] = None
    timestamp_policy: str
    parser_version: str
    options: Optional[str] = None
    fingerprint: str = Field(min_length=64, max_length=64)


class FileUploadResponse(BaseModel):
    """Response for CSV upload outcomes, including duplicate short-circuits."""

    file_id: Optional[str] = None
    data_source_id: str
    run_id: str
    data_revision: DataRevision
    filename: str
    status: UploadedFileStatus
    rows_processed: int
    columns_detected: list[str]
    time_ranges: dict[str, list[FiniteFloat]]
    resolution_status: Optional[ResolutionStatus] = None
    skipped_measurements: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    job_id: Optional[str] = None
    is_duplicate: bool = False
    interpretation: SourceInterpretationResponse


class FileUploadAcceptedResponse(BaseModel):
    """Durable identity returned while an uploaded file awaits ingestion."""

    file_id: Optional[str] = None
    data_source_id: str
    run_id: str
    filename: str
    status: IngestionJobStatus
    job_id: str
    is_duplicate: bool = False
    interpretation: SourceInterpretationResponse


class TimeSeriesData(BaseModel):
    """Time series data for a single variable."""

    variable_name: str
    variable_display_name: str
    unit: Optional[str]
    times: list[FiniteFloat]
    values: list[Optional[FiniteFloat]]


class ValidationFlagResponse(BaseModel):
    """Structured validation flag returned by normalized-data endpoints."""

    rule: str
    severity: Literal["info", "warn", "error"]
    message: str
    params: dict[str, Any] = Field(default_factory=dict)


class NormalizedMeasurementPoint(BaseModel):
    """Normalized measurement row for quality review and diagnostics.

    ``measurement_id`` is the curated row that curation writes target; it is null
    for a normalized row that was never curated (an unresolved unit), and so are
    ``curated_value_numeric`` and ``curated_quality``, the curated row's current value
    and quality after any curation edits.
    """

    id: str
    measurement_id: Optional[str] = None
    run_id: str
    data_source_id: str
    raw_measurement_id: str
    measurement_type_id: str
    measurement_type_version: Optional[int] = None
    variable_name: str
    variable_display_name: str
    unit: Optional[str] = None
    unit_resolution: UnitResolutionState
    normalization_metadata: Optional[dict[str, Any]] = None
    time_hours: FiniteFloat
    ts_utc: Optional[datetime] = None
    value_numeric: Optional[FiniteFloat] = None
    value_text: Optional[str] = None
    quality: Optional[MeasurementQuality] = None
    validation_flags: Optional[list[ValidationFlagResponse]] = None
    curated_value_numeric: Optional[FiniteFloat] = None
    curated_quality: Optional[MeasurementQuality] = None


class NormalizedMeasurementsResponse(BaseModel):
    """Normalized measurement rows for a run."""

    run_id: str
    total: int
    measurements: list[NormalizedMeasurementPoint]


class BioprocessDataResponse(BaseModel):
    """Response containing unified time grid and series data."""

    file_id: str
    filename: str
    unified_time: list[FiniteFloat]
    variables: list[TimeSeriesData]
    metadata: dict[str, Any]
