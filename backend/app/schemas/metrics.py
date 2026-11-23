"""Pydantic schemas for metrics API requests and responses."""

from datetime import datetime
from typing import Annotated, Any, Literal, Optional, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.experimental.missing_sentinel import MISSING

from app.core.listing import OffsetPage
from app.schemas.common import StrictNumber
from app.services.quality_rules import validate_rule_configs

MeasurementCategoryType = Literal["process_variable", "offline_assay", "calculated", "derived"]
QuantityKind = Literal[
    "concentration",
    "amount_in_vessel",
    "cumulative_amount_delivered",
    "volume",
    "cumulative_volume_withdrawn",
]
SPECIES_KINDS: frozenset[str] = frozenset(
    {"concentration", "amount_in_vessel", "cumulative_amount_delivered"}
)
Species = Annotated[Optional[str], Field(pattern=r"^[a-z][a-z0-9_]*$", max_length=50)]


def _validate_molar_mass_positive(v: Optional[float]) -> Optional[float]:
    """Validate molar_mass is positive if provided."""
    if v is not None and v <= 0:
        raise ValueError("molar_mass must be positive")
    return v


def _validate_sub_metric_codes_unique(
    v: Optional[list["SubMetricInput"]],
) -> Optional[list["SubMetricInput"]]:
    """Validate sub-metric codes are unique within the list."""
    if v:
        codes = [sm.code for sm in v]
        if len(codes) != len(set(codes)):
            raise ValueError("Sub-metric codes must be unique")
    return v


# The largest magnitude measurement_types.valid_range_* (Numeric(15, 6)) stores. A float
# just under 1e9 would round up to 1e9 on insert and overflow, so the bound is this value.
NUMERIC_15_6_MAX = 999_999_999.999999
RangeBound = Annotated[Optional[StrictNumber], Field(ge=-NUMERIC_15_6_MAX, le=NUMERIC_15_6_MAX)]


class SubMetricInput(BaseModel):
    """Sub-metric reference for create/update requests."""

    code: str = Field(..., min_length=1, max_length=50)
    display_name: Optional[str] = None
    priority: int = Field(default=0, ge=0, le=2147483647)


class SubMetricResponse(BaseModel):
    """Sub-metric response with display name."""

    code: str = Field(..., min_length=1)
    display_name: str = Field(..., min_length=1)
    priority: int


class MetricBase(BaseModel):
    """Base schema for metric data with DB-to-API field mapping."""

    model_config = ConfigDict(populate_by_name=True)

    display_name: str = Field(..., max_length=100)
    description: Optional[str] = None
    measurement_category: Optional[MeasurementCategoryType] = None
    default_unit_id: Optional[UUID] = None
    molar_mass: Optional[StrictNumber] = None
    method: Optional[str] = Field(None, max_length=100)
    basis: Optional[str] = Field(None, max_length=100)
    wavelength: Optional[StrictNumber] = Field(None, gt=0)
    assay_type: Optional[str] = Field(None, max_length=50)
    quantity_kind: Optional[QuantityKind] = None
    species: Species = None
    is_timeseries: bool = True
    alternative_names: list[str] = Field(default_factory=list)
    validation_min: RangeBound = None
    validation_max: RangeBound = None

    @field_validator("molar_mass")
    @classmethod
    def molar_mass_must_be_positive(cls, v: Optional[float]) -> Optional[float]:
        """Validate molar_mass is positive if provided."""
        return _validate_molar_mass_positive(v)

    @model_validator(mode="after")
    def check_validation_range(self) -> Self:
        """Validate min <= max for validation range."""
        if (
            self.validation_min is not None
            and self.validation_max is not None
            and self.validation_min > self.validation_max
        ):
            raise ValueError("validation_min must be <= validation_max")
        return self


class MetricCreate(MetricBase):
    """Schema for creating a new metric. Code is auto-generated from display_name."""

    sub_metrics: list[SubMetricInput] = Field(default_factory=list)

    @field_validator("sub_metrics")
    @classmethod
    def sub_metric_codes_must_be_unique(cls, v: list[SubMetricInput]) -> list[SubMetricInput]:
        """Validate sub-metric codes are unique within the list."""
        return _validate_sub_metric_codes_unique(v) or []


class MetricUpdate(BaseModel):
    """Schema for updating a metric. All fields optional."""

    model_config = ConfigDict(populate_by_name=True)

    display_name: str | MISSING = Field(MISSING, max_length=100)
    description: Optional[str] = None
    measurement_category: Optional[MeasurementCategoryType] = None
    default_unit_id: Optional[UUID] = None
    molar_mass: Optional[StrictNumber] = None
    method: Optional[str] = Field(None, max_length=100)
    basis: Optional[str] = Field(None, max_length=100)
    wavelength: Optional[StrictNumber] = Field(None, gt=0)
    assay_type: Optional[str] = Field(None, max_length=50)
    quantity_kind: Optional[QuantityKind] = None
    species: Species = None
    is_timeseries: bool | MISSING = MISSING
    alternative_names: list[str] | MISSING = MISSING
    sub_metrics: Optional[list[SubMetricInput]] = None
    validation_min: RangeBound = None
    validation_max: RangeBound = None

    @field_validator("molar_mass")
    @classmethod
    def molar_mass_must_be_positive(cls, v: Optional[float]) -> Optional[float]:
        """Validate molar_mass is positive if provided."""
        return _validate_molar_mass_positive(v)

    @field_validator("sub_metrics")
    @classmethod
    def sub_metric_codes_must_be_unique(
        cls, v: Optional[list[SubMetricInput]]
    ) -> Optional[list[SubMetricInput]]:
        """Validate sub-metric codes are unique within the list."""
        return _validate_sub_metric_codes_unique(v)

    @model_validator(mode="after")
    def check_validation_range(self) -> Self:
        """Validate min <= max for validation range."""
        if (
            self.validation_min is not None
            and self.validation_max is not None
            and self.validation_min > self.validation_max
        ):
            raise ValueError("validation_min must be <= validation_max")
        return self


class MetricResponse(MetricBase):
    """Full metric response with all fields."""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    display_name: str = Field(..., validation_alias="name")
    validation_min: Optional[float] = Field(None, validation_alias="valid_range_min")
    validation_max: Optional[float] = Field(None, validation_alias="valid_range_max")
    id: UUID
    code: str
    version: int = Field(..., validation_alias="current_version", ge=1)
    sub_metrics: list[SubMetricResponse] = Field(default_factory=list)
    is_active: bool = True
    is_reviewed: bool = True
    created_at: datetime
    updated_at: datetime


class MetricRevisionRead(BaseModel):
    """Historical metric revision snapshot."""

    model_config = ConfigDict(from_attributes=True)

    version: int = Field(..., ge=1)
    changed_at: datetime
    changed_by: str = Field(..., min_length=1)
    snapshot: dict[str, Any]
    change_note: Optional[str] = None


class QualityRuleConfig(BaseModel):
    """Quality-rule configuration for a measurement type."""

    rule: str = Field(..., min_length=1)
    params: dict[str, Any] = Field(default_factory=dict)
    severity: Literal["info", "warn", "error"] = "warn"


class QualityRuleConfigList(BaseModel):
    """Quality-rule configuration list response."""

    quality_rules: list[QualityRuleConfig]

    @field_validator("quality_rules")
    @classmethod
    def rules_must_be_registered(
        cls,
        value: list[QualityRuleConfig],
    ) -> list[QualityRuleConfig]:
        """Validate rule codes and params against the registry."""
        validate_rule_configs([rule.model_dump() for rule in value])
        return value


class MetricListItem(BaseModel):
    """Summary metric fields for list views."""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    code: str = Field(..., min_length=1)
    display_name: str = Field(..., validation_alias="name", min_length=1)
    measurement_category: Optional[MeasurementCategoryType] = None
    default_unit_id: Optional[UUID] = None
    method: Optional[str] = Field(None, max_length=100)
    basis: Optional[str] = Field(None, max_length=100)
    wavelength: Optional[float] = Field(None, gt=0)
    assay_type: Optional[str] = Field(None, max_length=50)
    quantity_kind: Optional[QuantityKind] = None
    species: Species = None
    is_timeseries: bool = True
    is_active: bool = True
    is_reviewed: bool = True
    updated_at: datetime


class MetricListResponse(OffsetPage):
    """Paginated list of metrics."""

    paging_after = "metrics"
    metrics: list[MetricListItem]
    total: int = Field(..., ge=0)


class MetricResolveRequest(BaseModel):
    """Request to resolve column names to metrics."""

    column_names: list[str]


class AmbiguousMetricResolution(BaseModel):
    """Ambiguous resolution with full metric objects (for metrics API)."""

    selected: Optional[MetricResponse] = None
    candidates: list[MetricResponse]


class MetricResolveResponse(BaseModel):
    """Response for metric resolution request."""

    resolved: dict[str, MetricResponse]
    unresolved: list[str]
    ambiguous: dict[str, AmbiguousMetricResolution]
