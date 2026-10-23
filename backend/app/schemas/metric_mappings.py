"""Schemas for metric mapping review APIs."""

from datetime import datetime
from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator

from app.core.listing import OffsetPage
from app.models.domain import UnitResolutionState

MappingResolutionMethod = Literal[
    "exact",
    "fuzzy",
    "auto_created",
    "manual",
    "fallback",
    "unresolved",
]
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


class MetricMappingCandidate(BaseModel):
    """Candidate metric considered during automated resolution."""

    code: str = Field(..., min_length=1)
    measurement_type_id: Optional[UUID] = None
    display_name: Optional[str] = None
    is_reviewed: Optional[bool] = None


class MetricMappingDataSourceSummary(BaseModel):
    """Source file/data-source details for a mapping row."""

    id: UUID
    run_id: UUID
    source_type: str = Field(..., min_length=1)
    source_name: Optional[str] = None
    uploaded_file_id: Optional[UUID] = None
    uploaded_filename: Optional[str] = None
    checksum: Optional[str] = None
    ingested_at: Optional[datetime] = None


class MetricMappingSampleValue(BaseModel):
    """Small raw-row sample for frontend review tables."""

    row_index: int
    time_hours: Optional[float] = None
    value_raw: Optional[str] = None
    value_numeric: Optional[float] = None
    unit_raw: Optional[str] = None


class MetricMappingSourceContext(BaseModel):
    """Raw source context for one original column."""

    raw_count: int = Field(..., ge=0)
    unit_raw_values: list[str] = Field(default_factory=list)
    time_hours_min: Optional[float] = None
    time_hours_max: Optional[float] = None
    value_numeric_min: Optional[float] = None
    value_numeric_max: Optional[float] = None
    sample_values: list[MetricMappingSampleValue] = Field(default_factory=list)


class MetricMappingRead(BaseModel):
    """Reviewable column-to-metric mapping row."""

    id: UUID
    data_source_id: UUID
    run_id: UUID
    original_column: str = Field(..., min_length=1)
    current_metric: Optional[MetricMappingMetricSummary] = None
    unit: Optional[MetricMappingUnitSummary] = None
    unit_resolution: UnitResolutionState
    unit_symbol_raw: Optional[str] = None
    resolution_method: MappingResolutionMethod
    confidence: float = Field(..., ge=0, le=100)
    candidates: list[MetricMappingCandidate] = Field(default_factory=list)
    is_confirmed: bool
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
    resolution_method: Optional[MappingResolutionMethod] = None
    confidence: Optional[float] = Field(None, ge=0, le=100)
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


class DimensionlessReviewAvailability(BaseModel):
    """Metrics the active reviewed catalogue approves as dimensionless."""

    metric_ids: list[UUID]


class DimensionlessReviewPreview(BaseModel):
    """Identity and size of the exact source-unit batch shown for confirmation."""

    manifest_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    observation_count: int = Field(ge=1, le=1000)
    sources: list[str] = Field(min_length=1, max_length=1000)


class DimensionlessReviewConfirm(BaseModel):
    """Explicit unitless consent bound to the server's reviewed manifest."""

    model_config = {"extra": "forbid"}
    manifest_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    dimensionless: bool

    @field_validator("dimensionless", mode="before")
    @classmethod
    def explicit_confirmation(cls, value):
        """Refuse missing, false or coercible consent."""
        if value is not True:
            raise ValueError("Explicit unitless confirmation is required")
        return value


class DimensionlessReviewResult(BaseModel):
    """Published revision after an atomic unit review."""

    data_revision: str = Field(pattern=r"^(0|[1-9][0-9]*)$")
    changed_observations: int = Field(ge=1, le=1000)
