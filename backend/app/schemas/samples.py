"""Schemas for sample and offline assay read/write APIs."""

from datetime import datetime
from typing import Annotated, Any, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.services.run_data_revisions import DataRevision

QualityValue = Literal["good", "suspect", "bad"]
# Manual entry is a write path into the same columns ingestion fills, and the database
# now refuses non-finite measurement numbers outright; rejecting them here turns a
# constraint violation into a 422 that names the field (#649).
FiniteFloat = Annotated[float, Field(allow_inf_nan=False)]


class SampleRead(BaseModel):
    """Run-scoped sample record with time and source provenance."""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    run_id: UUID
    data_source_id: Optional[UUID] = None
    sample_code: str = Field(..., min_length=1)
    sample_name: Optional[str] = None
    sample_time_hours: Optional[float] = None
    sample_ts_utc: Optional[datetime] = None
    sample_ts_raw: Optional[str] = None
    timezone: Optional[str] = None
    time_source: str = Field(..., min_length=1)
    source_type: Optional[str] = None
    run_event_id: Optional[UUID] = None
    phase_label: Optional[str] = None
    sample_metadata: Optional[dict[str, Any]] = Field(default=None, alias="metadata")
    created_at: datetime
    updated_at: datetime


class SampleMutationResponse(SampleRead):
    """New sample paired with the run's resulting data revision."""

    data_revision: DataRevision


class SampleCreateRequest(BaseModel):
    """Request body for creating one run-scoped sample via manual entry.

    At least one time anchor (``sample_time_hours`` or ``sample_ts_utc``) is
    required so the sample can be placed on the run timeline.
    """

    sample_code: str = Field(..., min_length=1)
    sample_name: Optional[str] = None
    sample_time_hours: Optional[FiniteFloat] = None
    sample_ts_utc: Optional[datetime] = None
    sample_ts_raw: Optional[str] = None
    timezone: Optional[str] = None
    time_source: str = Field(default="manual", min_length=1)
    source_type: Optional[str] = "manual"
    phase_label: Optional[str] = None
    metadata: Optional[dict[str, Any]] = None

    @model_validator(mode="after")
    def _require_time_anchor(self) -> "SampleCreateRequest":
        if self.sample_time_hours is None and self.sample_ts_utc is None:
            raise ValueError("Provide sample_time_hours or sample_ts_utc")
        return self


class SampleListResponse(BaseModel):
    """Paginated sample list for a run."""

    samples: list[SampleRead]
    total: int = Field(..., ge=0)
    limit: int = Field(..., ge=1)
    offset: int = Field(..., ge=0)
    has_more: bool
    next_cursor: Optional[UUID] = None


class AssayResultRead(BaseModel):
    """Offline assay result linked to sample and metric identity."""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    sample_id: UUID
    run_id: UUID
    data_source_id: Optional[UUID] = None
    measurement_type_id: UUID
    metric_code: str = Field(..., min_length=1)
    metric_display_name: str = Field(..., min_length=1)
    measurement_type_version: Optional[int] = Field(default=None, ge=1)
    unit_id: Optional[UUID] = None
    unit_symbol: Optional[str] = None
    measurement_id: Optional[UUID] = None
    value_numeric: Optional[float] = None
    value_text: Optional[str] = None
    value_json: Optional[dict[str, Any] | list[Any]] = None
    method: Optional[str] = None
    preparation: Optional[str] = None
    dilution_factor: Optional[float] = None
    quality: QualityValue
    validation_flags: Optional[list[dict[str, Any]]] = None
    result_metadata: Optional[dict[str, Any]] = Field(default=None, alias="metadata")
    created_at: datetime
    updated_at: datetime


class AssayResultMutationResponse(AssayResultRead):
    """New assay result paired with the run's resulting data revision."""

    data_revision: DataRevision


class AssayResultCreateRequest(BaseModel):
    """Request body for creating one offline assay result via manual entry.

    Exactly one value field (``value_numeric``, ``value_text``, or ``value_json``)
    and exactly one unit selector (``unit_id`` or ``unit_symbol``) must be given.
    The analyte is resolved from ``measurement_type_code`` against the metric
    registry so results carry canonical metric identity.
    """

    measurement_type_code: str = Field(..., min_length=1)
    measurement_type_version: Optional[int] = Field(default=None, ge=1)
    unit_id: Optional[UUID] = None
    unit_symbol: Optional[str] = Field(default=None, min_length=1)
    value_numeric: Optional[FiniteFloat] = None
    value_text: Optional[str] = None
    value_json: Optional[dict[str, Any] | list[Any]] = None
    method: Optional[str] = None
    preparation: Optional[str] = None
    dilution_factor: Optional[Annotated[float, Field(gt=0, allow_inf_nan=False)]] = None
    quality: QualityValue = "good"
    note: Optional[str] = Field(default=None, min_length=1)
    metadata: Optional[dict[str, Any]] = None

    @model_validator(mode="after")
    def _require_single_value_and_unit(self) -> "AssayResultCreateRequest":
        populated = [
            value
            for value in (self.value_numeric, self.value_text, self.value_json)
            if value is not None
        ]
        if len(populated) != 1:
            raise ValueError("Exactly one value field must be provided")
        if (self.unit_id is None) == (self.unit_symbol is None):
            raise ValueError("Provide exactly one of unit_id or unit_symbol")
        return self


class AssayResultListResponse(BaseModel):
    """Paginated assay result list."""

    assay_results: list[AssayResultRead]
    total: int = Field(..., ge=0)
    limit: int = Field(..., ge=1)
    offset: int = Field(..., ge=0)
    has_more: bool
    next_cursor: Optional[UUID] = None
