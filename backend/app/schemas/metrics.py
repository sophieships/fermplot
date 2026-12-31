"""Pydantic schemas for metrics API requests and responses."""

from datetime import datetime
from typing import Annotated, Any, Literal, Optional, Self
from uuid import UUID

from pydantic import MISSING, BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.listing import OffsetPage
from app.core.measurement_category import MeasurementCategoryType
from app.core.quantity_kinds import QuantityKind
from app.schemas.common import (
    Closed,
    Digest,
    JsonInteger,
    ResponseModel,
    StrictNumber,
    allow_omitted_response_fields,
)
from app.services.quality_rules import validate_rule_configs

Species = Annotated[Optional[str], Field(pattern=r"^[a-z][a-z0-9_]*$", max_length=50)]
MetricName = Annotated[str, Field(min_length=1, max_length=100, pattern=r"\S")]
AnalysisRole = Literal["biomass", "product", "substrate", "peak"]


def _validate_sub_metric_codes_unique(
    v: Optional[list["SubMetricInput"]],
) -> Optional[list["SubMetricInput"]]:
    """Validate sub-metric codes are unique within the list."""
    if v is not None:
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
    priority: JsonInteger = Field(default=0, ge=0, le=2147483647)


class SubMetricResponse(BaseModel):
    """Sub-metric response with display name."""

    code: str = Field(..., min_length=1)
    display_name: str = Field(..., min_length=1)
    priority: int


class MetricBase(BaseModel):
    """Base schema for metric data with DB-to-API field mapping."""

    model_config = ConfigDict(populate_by_name=True)

    display_name: MetricName
    description: Optional[str] = None
    measurement_category: Optional[MeasurementCategoryType] = None
    default_unit_id: Optional[UUID] = None
    method: Optional[str] = Field(None, max_length=100)
    basis: Optional[str] = Field(None, max_length=100)
    wavelength: Optional[StrictNumber] = Field(None, gt=0)
    assay_type: Optional[str] = Field(None, max_length=50)
    quantity_kind: Optional[QuantityKind] = None
    analysis_role: AnalysisRole | None = None
    species: Species = None
    reported_as: Species = None
    is_timeseries: bool = True
    alternative_names: list[str] = Field(default_factory=list)
    validation_min: RangeBound = None
    validation_max: RangeBound = None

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

    display_name: MetricName | MISSING = MISSING
    description: Optional[str] = None
    measurement_category: Optional[MeasurementCategoryType] = None
    default_unit_id: Optional[UUID] = None
    method: Optional[str] = Field(None, max_length=100)
    basis: Optional[str] = Field(None, max_length=100)
    wavelength: Optional[StrictNumber] = Field(None, gt=0)
    assay_type: Optional[str] = Field(None, max_length=50)
    quantity_kind: Optional[QuantityKind] = None
    analysis_role: AnalysisRole | None = None
    species: Species = None
    reported_as: Species = None
    is_timeseries: bool | MISSING = MISSING
    alternative_names: list[str] | MISSING = MISSING
    sub_metrics: Optional[list[SubMetricInput]] = None
    validation_min: RangeBound = None
    validation_max: RangeBound = None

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


class MetricApproval(Closed):
    review_digest: Digest
    absent_unit: Literal["withhold", "adopt_canonical"]


class CalculationReview(ResponseModel):
    status: Literal["approved", "pending", "needs_unit", "invalid_unit", "operator_review"]
    unit: str | None = None
    dimension: str | None = None
    conversion: str | None = None
    source_units: list[str] | None = None
    absent_unit: Literal["withhold", "adopt_canonical"] | None = None
    review_digest: Digest | None = None


class MetricResponse(MetricBase, ResponseModel):
    """Full metric response with all fields."""

    model_config = ConfigDict(
        from_attributes=True,
        populate_by_name=True,
        json_schema_extra=allow_omitted_response_fields("calculation"),
    )

    calculation: CalculationReview | None = Field(default=None, exclude_if=lambda v: v is None)
    display_name: str = Field(min_length=1)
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


class MetricRevisionRead(ResponseModel):
    """Historical metric revision snapshot."""

    model_config = ConfigDict(from_attributes=True)

    version: int = Field(..., ge=1)
    changed_at: datetime
    changed_by: str = Field(..., min_length=1)
    snapshot: dict[str, Any]
    change_note: Optional[str] = None


class QualityRuleConfig(ResponseModel):
    """Quality-rule configuration for a measurement type."""

    rule: str = Field(..., min_length=1)
    params: dict[str, Any] = Field(default_factory=dict)
    severity: Literal["info", "warn", "error"] = "info"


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


class MetricListItem(ResponseModel):
    """Summary metric fields for list views."""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    code: str = Field(..., min_length=1)
    display_name: str = Field(min_length=1)
    measurement_category: Optional[MeasurementCategoryType] = None
    default_unit_id: Optional[UUID] = None
    method: Optional[str] = Field(None, max_length=100)
    basis: Optional[str] = Field(None, max_length=100)
    wavelength: Optional[float] = Field(None, gt=0)
    assay_type: Optional[str] = Field(None, max_length=50)
    quantity_kind: Optional[QuantityKind] = None
    species: Species = None
    reported_as: Species = None
    analysis_role: AnalysisRole | None
    is_timeseries: bool = True
    is_active: bool = True
    is_reviewed: bool = True
    updated_at: datetime


class MetricListResponse(OffsetPage):
    """Paginated list of metrics."""

    paging_after = "metrics"
    approved_codes: list[str] = Field(default_factory=list)
    metrics: list[MetricListItem]
    total: int = Field(..., ge=0)
