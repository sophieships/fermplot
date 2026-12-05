"""Pydantic schemas for bioprocess data responses and time series."""

from datetime import datetime
from typing import Any, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, Field

from app.core.ingestion_status import IngestionJobStatus, UploadedFileStatus
from app.core.listing import OffsetPage
from app.core.quality import MeasurementQuality
from app.models.domain import UnitResolutionState
from app.schemas.common import FiniteFloat, ResponseModel
from app.schemas.data_revision import DataRevision
from app.schemas.source_profile_matches import SourceProfileReference


class AmbiguousResolution(BaseModel):
    """Ambiguous metric resolution with selected and candidate codes."""

    selected: str
    candidates: list[str]


class ResolutionStatus(ResponseModel):
    """Resolution summary for uploaded CSV columns."""

    resolved: list[str] = Field(default_factory=list)
    auto_created: list[str] = Field(default_factory=list)
    ambiguous: dict[str, AmbiguousResolution] = Field(default_factory=dict)
    fallback: list[str] = Field(default_factory=list)
    unresolved: list[str] = Field(default_factory=list)


class SourceInterpretationResponse(ResponseModel):
    """Immutable parser choices applied to an uploaded source."""

    kind: Literal["timeseries", "assay"]
    timezone: Optional[str] = None
    timestamp_policy: str
    parser_version: str
    options: Optional[str] = None
    fingerprint: str = Field(min_length=64, max_length=64)


class FileUploadResponse(ResponseModel):
    """Response for CSV upload outcomes, including duplicate short-circuits.

    ``source_profile`` names the profile and revision the source was read under.
    """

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
    source_profile: SourceProfileReference | None = None


class FileUploadAcceptedResponse(ResponseModel):
    """Durable identity returned while an uploaded file awaits ingestion.

    ``source_profile`` names the profile and revision the source is read under.
    """

    file_id: Optional[str] = None
    data_source_id: str
    run_id: str
    filename: str
    status: IngestionJobStatus
    job_id: str
    is_duplicate: bool = False
    interpretation: SourceInterpretationResponse
    source_profile: SourceProfileReference | None = None


class ValidationFlagResponse(ResponseModel):
    """Structured validation flag returned with a stored point."""

    rule: str
    severity: Literal["info", "warn", "error"]
    message: str
    params: dict[str, Any] = Field(default_factory=dict)


class StoredPointRead(ResponseModel):
    """One stored point of a run, as ingestion wrote it and as curation left it.

    ``data_source_id``, ``column_name`` and ``row_index`` are the source cell a curation
    write targets. ``value_numeric``, ``quality`` and ``validation_flags`` are the
    generation's own; ``curated_value_numeric`` and ``curated_quality`` are the point after
    the applied point overrides.
    """

    run_id: str
    data_source_id: str
    column_name: str
    row_index: int
    measurement_type_id: str
    measurement_type_version: Optional[int] = None
    variable_name: str
    unit: Optional[str] = None
    unit_resolution: UnitResolutionState
    time_hours: FiniteFloat
    ts_utc: Optional[datetime] = None
    value_numeric: Optional[FiniteFloat] = None
    quality: MeasurementQuality
    validation_flags: Optional[list[ValidationFlagResponse]] = None
    curated_value_numeric: Optional[FiniteFloat] = None
    curated_quality: MeasurementQuality


class StoredPointsResponse(BaseModel):
    """Stored points of a run."""

    run_id: str
    total: int
    measurements: list[StoredPointRead]


class FlaggedPointCuration(BaseModel):
    """The applied curation that last set a reading's quality."""

    id: UUID
    action_type: str
    reason: str | None


class FlaggedPointRead(BaseModel):
    """A flagged channel reading at its effective quality and value."""

    data_source_id: UUID
    column_name: str
    row_index: int
    metric_code: str
    metric_name: str
    unit: str | None
    time_hours: FiniteFloat | None
    value: FiniteFloat | None
    quality: MeasurementQuality
    validation_flags: list[ValidationFlagResponse]
    curation: FlaggedPointCuration | None


class FlaggedPointsResponse(OffsetPage):
    """One page of a run's suspect and bad readings."""

    points: list[FlaggedPointRead]
