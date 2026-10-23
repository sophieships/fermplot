"""Bounded factor, planned-unit and typed condition authoring contracts."""

import re
from decimal import Decimal, InvalidOperation
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator, model_validator

from app.core.study_limits import PLANNING_LIMITS
from app.schemas.experiments import LongText, Program

FactorKindInput = Literal["numeric", "categorical"]
ConditionKindInput = Literal["planned", "recorded"]
SampleRoleInput = Literal["treatment", "control", "blank"]
DesignRoleInput = Literal["factorial", "center_point", "validation", "unspecified"]
ReplicateKindInput = Literal["biological", "technical", "unspecified"]
_DECIMAL = re.compile(r"^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$")


class FactorUpsert(BaseModel):
    """Create a factor or patch its current immutable definition content."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    id: UUID | None = None
    name: str | None = Field(None, min_length=1, max_length=120)
    kind: FactorKindInput | None = None
    position: int | None = Field(None, ge=1, le=2147483647, strict=True)
    unit_id: UUID | None = None
    dimensionless: StrictBool | None = None
    levels: list[Annotated[str, Field(min_length=1, max_length=120)]] | None = Field(
        None, min_length=1, max_length=100
    )

    @model_validator(mode="after")
    def validate_required_values(self) -> "FactorUpsert":
        """Require complete new identities and reject clearing required metadata."""
        for field in ("name", "kind", "position", "dimensionless"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        if self.id is None and any(
            getattr(self, field) is None for field in ("name", "kind", "position")
        ):
            raise ValueError("New factors require name, kind and position")
        if self.levels is not None and len(set(self.levels)) != len(self.levels):
            raise ValueError("Factor levels must be unique")
        return self


class RetireDesignItem(BaseModel):
    """Retire an existing definition or unit while retaining its evidence."""

    model_config = ConfigDict(extra="forbid")
    id: UUID
    retire: Literal[True]

    @field_validator("retire", mode="before")
    @classmethod
    def validate_explicit_retirement(cls, value):
        """Require a JSON true boolean for an explicit retirement."""
        if value is not True:
            raise ValueError("Retirement requires true")
        return value


class FactorBatch(BaseModel):
    """Atomic batch of factor upserts and retirements."""

    model_config = ConfigDict(extra="forbid")
    factors: list[FactorUpsert | RetireDesignItem] = Field(
        min_length=1, max_length=PLANNING_LIMITS["factors"]
    )


class UnitUpsert(BaseModel):
    """Create a planned unit or edit explicit supplied design fields."""

    model_config = ConfigDict(extra="forbid")
    id: UUID | None = None
    label: Program = None
    position: int | None = Field(None, ge=1, le=2147483647, strict=True)
    sample_role: SampleRoleInput | None = None
    design_role: DesignRoleInput | None = None
    replicate_kind: ReplicateKindInput | None = None
    block_label: Program = None
    replicate_group: Program = None
    placement: Program = None
    note: LongText = None

    @model_validator(mode="after")
    def validate_required_values(self) -> "UnitUpsert":
        """Require an explicit role for a new unit and preserve required fields."""
        for field in ("position", "sample_role", "design_role", "replicate_kind"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        if self.id is None and (self.position is None or self.sample_role is None):
            raise ValueError("New units require position and an explicit sample role")
        return self


class UnitBatch(BaseModel):
    """Atomic batch of planned-unit upserts and retirements, bounded by the planned-unit limit."""

    model_config = ConfigDict(extra="forbid")
    units: list[UnitUpsert | RetireDesignItem] = Field(
        min_length=1, max_length=PLANNING_LIMITS["planned_units"]
    )


class ConditionValue(BaseModel):
    """One typed planned or recorded value authored against the current factor version."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    unit_id: UUID
    factor_id: UUID
    kind: ConditionKindInput
    value_numeric: str | None = Field(None, min_length=1, max_length=80)
    value_categorical: str | None = Field(None, min_length=1, max_length=120)
    provenance: str | None = Field(None, min_length=1, max_length=2000)
    reason: str | None = Field(None, min_length=1, max_length=2000)

    @field_validator("value_numeric")
    @classmethod
    def validate_decimal(cls, value: str | None) -> str | None:
        """Require finite decimal values without storage rounding or excess precision."""
        if value is None:
            return None
        if not _DECIMAL.fullmatch(value):
            raise ValueError("Numeric values must be decimal strings")
        try:
            decimal = Decimal(value)
        except InvalidOperation as exc:
            raise ValueError("Invalid decimal") from exc
        if not decimal.is_finite():
            raise ValueError("Numeric values must be finite")
        digits = decimal.as_tuple().digits
        exponent = decimal.as_tuple().exponent
        fractional = max(-exponent, 0)
        integer = max(len(digits) + exponent, 0)
        if fractional > 18 or integer + fractional > 38:
            raise ValueError("Numeric values allow 38 digits and 18 fractional places")
        return format(decimal, "f")

    @model_validator(mode="after")
    def validate_value_and_provenance(self) -> "ConditionValue":
        """Require one typed value and provenance for recorded conditions."""
        if (self.value_numeric is None) == (self.value_categorical is None):
            raise ValueError("Exactly one typed value is required")
        if self.kind == "recorded" and self.provenance is None:
            raise ValueError("Recorded values require provenance")
        if self.kind == "planned" and (self.provenance is not None or self.reason is not None):
            raise ValueError("Planned values do not carry recorded provenance")
        return self


class ConditionClear(BaseModel):
    """Clear a current assignment without deleting its retained history."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    unit_id: UUID
    factor_id: UUID
    kind: ConditionKindInput
    clear: Literal[True]
    reason: str | None = Field(None, min_length=1, max_length=2000)

    @field_validator("clear", mode="before")
    @classmethod
    def validate_explicit_clear(cls, value):
        """Require a JSON true boolean for an explicit clear."""
        if value is not True:
            raise ValueError("Clearing requires true")
        return value

    @model_validator(mode="after")
    def validate_recorded_reason(self) -> "ConditionClear":
        """Require an explanation when clearing recorded evidence."""
        if self.kind == "recorded" and self.reason is None:
            raise ValueError("Clearing a recorded value requires a reason")
        return self


class ConditionBatch(BaseModel):
    """Atomic bounded planned/recorded cell assignments and clears."""

    model_config = ConfigDict(extra="forbid")
    assignments: list[ConditionValue | ConditionClear] = Field(min_length=1, max_length=10000)

    @model_validator(mode="after")
    def validate_matrix_extent(self) -> "ConditionBatch":
        """Limit one batch to the planned-unit and factor limits."""
        units, factors = PLANNING_LIMITS["planned_units"], PLANNING_LIMITS["factors"]
        if len({item.unit_id for item in self.assignments}) > units:
            raise ValueError(f"At most {units} units can be edited together")
        if len({item.factor_id for item in self.assignments}) > factors:
            raise ValueError(f"At most {factors} factors can be edited together")
        return self


class FactorVersionRead(BaseModel):
    """Resolved immutable factor definition content."""

    model_config = ConfigDict(from_attributes=True)
    id: UUID
    version: int
    name: str
    kind: FactorKindInput
    unit_id: UUID | None
    dimensionless: bool
    levels: list[str] | None


class FactorRead(BaseModel):
    """Stable factor identity and its latest definition version."""

    id: UUID
    name: str
    kind: FactorKindInput
    position: int
    retired_at: datetime | None
    active_version: FactorVersionRead


class FactorListResponse(BaseModel):
    """Bounded factor discovery including retained retired definitions."""

    factors: list[FactorRead]
    total: int
    limit: int
    offset: int


class PlannedUnitRead(BaseModel):
    """One planned unit with retained role, placement and current execution identity."""

    model_config = ConfigDict(from_attributes=True)
    id: UUID
    current_run_id: UUID | None
    label: str | None
    position: int
    sample_role: str
    design_role: str
    replicate_kind: str
    block_label: str | None
    replicate_group: str | None
    placement: str | None
    note: str | None
    retired_at: datetime | None


class UnitListResponse(BaseModel):
    """Bounded planned-unit page including retained retired slots."""

    units: list[PlannedUnitRead]
    total: int
    limit: int
    offset: int


class ConditionRead(BaseModel):
    """Current typed assignment pinned to the definition used by its author."""

    id: UUID
    unit_id: UUID
    factor_id: UUID
    kind: ConditionKindInput
    value_numeric: str | None
    value_categorical: str | None
    provenance: str | None
    reason: str | None
    actor: str
    actor_principal_id: UUID | None
    created_at: datetime
    factor_version: FactorVersionRead


class ConditionListResponse(BaseModel):
    """Bounded current assignment page with planned and recorded values kept distinct."""

    assignments: list[ConditionRead]
    total: int
    limit: int
    offset: int
