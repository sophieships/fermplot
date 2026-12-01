"""Schemas for metric mapping review APIs."""

from datetime import datetime
from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator
from pydantic.experimental.missing_sentinel import MISSING

from app.core.listing import OffsetPage
from app.models.domain import ChannelIgnoreReason, UnitResolutionState
from app.schemas.common import ResponseModel, StrictNumber
from app.schemas.source_profile_matches import SourceProfileReference

MappingReviewMethod = Literal[
    "exact",
    "fuzzy",
    "auto_created",
    "manual",
    "fallback",
    "unresolved",
]
MappingResolutionMethod = Literal[MappingReviewMethod, "profile"]
MappingConfirmationState = Literal["all", "confirmed", "unconfirmed"]


class MetricMappingMetricSummary(BaseModel):
    """Metric identity shown in mapping review responses."""

    id: UUID
    code: str = Field(..., min_length=1)
    display_name: str = Field(..., min_length=1)
    version: int = Field(..., ge=1)
    is_reviewed: bool


class MetricMappingUnitSummary(BaseModel):
    """Unit details shown in mapping review responses."""

    id: UUID
    symbol: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1)
    unit_type: str = Field(..., min_length=1)


class MetricMappingCandidate(ResponseModel):
    """Candidate metric considered during automated resolution."""

    code: str = Field(..., min_length=1)
    measurement_type_id: Optional[UUID] = None
    display_name: Optional[str] = None
    is_reviewed: Optional[bool] = None


class MetricMappingDataSourceSummary(ResponseModel):
    """Source file/data-source details for a mapping row."""

    id: UUID
    run_id: UUID
    source_type: str = Field(..., min_length=1)
    source_name: Optional[str] = None
    uploaded_file_id: Optional[UUID] = None
    uploaded_filename: Optional[str] = None
    checksum: Optional[str] = None
    ingested_at: Optional[datetime] = None


class MetricMappingSampleValue(ResponseModel):
    """Small raw-row sample for frontend review tables."""

    row_index: int
    time_hours: Optional[float] = None
    value_numeric: Optional[float] = None
    unit_raw: Optional[str] = None


class MetricMappingSourceContext(ResponseModel):
    """Source context for one original column.

    ``raw_count`` is None when the column has no stored point, not that the column is empty.
    """

    raw_count: Optional[int] = Field(..., ge=0)
    unit_raw_values: list[str] = Field(default_factory=list)
    time_hours_min: Optional[float] = None
    time_hours_max: Optional[float] = None
    value_numeric_min: Optional[float] = None
    value_numeric_max: Optional[float] = None
    sample_values: list[MetricMappingSampleValue] = Field(default_factory=list)


class MetricMappingRead(ResponseModel):
    """Reviewable column-to-metric mapping row.

    ``ignore_reason`` is set on a ``profile`` mapping whose channel rule ignores the column.
    ``source_profile`` names the revision whose channel rule gives a ``profile`` mapping its
    binding: the source's rules pin, when its rule binds the column as the mapping does.
    It is null for any other method, and when the pin's rule binds the column otherwise.
    """

    id: UUID
    data_source_id: UUID
    run_id: UUID
    original_column: str = Field(..., min_length=1)
    current_metric: Optional[MetricMappingMetricSummary] = None
    unit: Optional[MetricMappingUnitSummary] = None
    unit_resolution: UnitResolutionState
    unit_symbol_raw: Optional[str] = None
    admissible_unit_ids: tuple[UUID, ...] | None = None
    resolution_method: MappingResolutionMethod
    confidence: float = Field(..., ge=0, le=100)
    candidates: list[MetricMappingCandidate] = Field(default_factory=list)
    is_confirmed: bool
    ignore_reason: Optional[ChannelIgnoreReason] = None
    source_profile: Optional[SourceProfileReference] = None
    data_source: MetricMappingDataSourceSummary
    source_data_context: MetricMappingSourceContext
    created_at: datetime
    updated_at: datetime


class MetricMappingListResponse(OffsetPage):
    """Paginated metric mapping review response."""

    paging_after = "mappings"
    mappings: list[MetricMappingRead]
    total: int = Field(..., ge=0)
    limit: int = Field(..., ge=1)
    offset: int = Field(..., ge=0)
    has_more: bool


class MetricMappingUpdate(BaseModel):
    """Manual mapping metadata update."""

    measurement_type_code: Optional[str] = Field(None, min_length=1)
    unit_id: Optional[UUID] = None
    unit_symbol: Optional[str] = Field(None, min_length=1)
    clear_unit: bool = False
    resolution_method: MappingReviewMethod | MISSING = MISSING
    confidence: StrictNumber | MISSING = Field(MISSING, ge=0, le=100)
    candidates: Optional[list[str]] = None
    confirm: bool = False

    @field_validator("candidates")
    @classmethod
    def candidate_codes_must_be_unique(cls, value: Optional[list[str]]) -> Optional[list[str]]:
        """Reject duplicate candidate metric codes."""
        if value is None:
            return value
        stripped = [candidate.strip() for candidate in value if candidate.strip()]
        if len(stripped) != len(set(stripped)):
            raise ValueError("candidate codes must be unique")
        return stripped

    @model_validator(mode="after")
    def check_unit_selector(self) -> "MetricMappingUpdate":
        """Require callers to choose one unit addressing mode."""
        unit_fields = [
            self.unit_id is not None,
            self.unit_symbol is not None,
            self.clear_unit,
        ]
        if sum(unit_fields) > 1:
            raise ValueError("Use only one of unit_id, unit_symbol, or clear_unit")
        return self


class MetricMappingConfirmRequest(BaseModel):
    """Optional body for confirming a mapping."""

    note: Optional[str] = Field(None, max_length=500)
