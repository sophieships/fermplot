"""Schemas for sample and offline assay read APIs."""

from datetime import datetime
from typing import Any, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

QualityValue = Literal["good", "suspect", "bad"]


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


class SampleListResponse(BaseModel):
    """Paginated sample list for a run."""

    samples: list[SampleRead]
    total: int = Field(..., ge=0)
    limit: int = Field(..., ge=1)
    offset: int = Field(..., ge=0)
    has_more: bool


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


class AssayResultListResponse(BaseModel):
    """Paginated assay result list."""

    assay_results: list[AssayResultRead]
    total: int = Field(..., ge=0)
    limit: int = Field(..., ge=1)
    offset: int = Field(..., ge=0)
    has_more: bool
