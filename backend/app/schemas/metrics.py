"""Pydantic schemas for metrics API requests and responses."""

from datetime import datetime
from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class MetricBase(BaseModel):
    """Base schema for metric data with DB-to-API field mapping."""

    model_config = ConfigDict(populate_by_name=True)

    display_name: str = Field(..., alias="name")
    description: Optional[str] = None
    measurement_category: Optional[
        Literal["process_variable", "offline_assay", "calculated", "derived"]
    ] = None
    default_unit_id: Optional[UUID] = None
    molar_mass: Optional[float] = None
    is_timeseries: bool = True
    alternative_names: list[str] = Field(default_factory=list)
    validation_min: Optional[float] = Field(None, alias="valid_range_min")
    validation_max: Optional[float] = Field(None, alias="valid_range_max")

    @field_validator("molar_mass")
    @classmethod
    def molar_mass_must_be_positive(cls, v: Optional[float]) -> Optional[float]:
        """Validate molar_mass is positive if provided."""
        if v is not None and v <= 0:
            raise ValueError("molar_mass must be positive")
        return v

    @model_validator(mode="after")
    def check_validation_range(self) -> "MetricBase":
        """Validate min <= max for validation range."""
        if self.validation_min is not None and self.validation_max is not None:
            if self.validation_min > self.validation_max:
                raise ValueError("validation_min must be <= validation_max")
        return self


class MetricCreate(MetricBase):
    """Schema for creating a new metric. Code is auto-generated from display_name."""

    pass


class MetricUpdate(BaseModel):
    """Schema for updating a metric. All fields optional."""

    model_config = ConfigDict(populate_by_name=True)

    display_name: Optional[str] = Field(None, alias="name")
    description: Optional[str] = None
    measurement_category: Optional[
        Literal["process_variable", "offline_assay", "calculated", "derived"]
    ] = None
    default_unit_id: Optional[UUID] = None
    molar_mass: Optional[float] = None
    is_timeseries: Optional[bool] = None
    alternative_names: Optional[list[str]] = None
    validation_min: Optional[float] = Field(None, alias="valid_range_min")
    validation_max: Optional[float] = Field(None, alias="valid_range_max")

    @field_validator("molar_mass")
    @classmethod
    def molar_mass_must_be_positive(cls, v: Optional[float]) -> Optional[float]:
        """Validate molar_mass is positive if provided."""
        if v is not None and v <= 0:
            raise ValueError("molar_mass must be positive")
        return v

    @model_validator(mode="after")
    def check_validation_range(self) -> "MetricUpdate":
        """Validate min <= max for validation range."""
        if self.validation_min is not None and self.validation_max is not None:
            if self.validation_min > self.validation_max:
                raise ValueError("validation_min must be <= validation_max")
        return self


class MetricResponse(MetricBase):
    """Full metric response with all fields."""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    code: str
    is_active: bool = True
    is_reviewed: bool = True
    created_at: datetime
    updated_at: datetime


class MetricListResponse(BaseModel):
    """Paginated list of metrics."""

    items: list[MetricResponse]
    total: int
    limit: int
    offset: int


class MetricResolveRequest(BaseModel):
    """Request to resolve column names to metrics."""

    column_names: list[str]


class AmbiguousMetricResolution(BaseModel):
    """Ambiguous resolution with full metric objects (for metrics API)."""

    selected: MetricResponse
    candidates: list[MetricResponse]


class MetricResolveResponse(BaseModel):
    """Response for metric resolution request."""

    resolved: dict[str, MetricResponse]
    unresolved: list[str]
    ambiguous: dict[str, AmbiguousMetricResolution]
