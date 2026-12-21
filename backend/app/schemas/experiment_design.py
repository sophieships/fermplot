"""Bounded factor, planned-unit and typed condition authoring contracts."""

from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    MISSING,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    field_validator,
    model_validator,
)

from app.core.listing import OffsetPage
from app.core.numeric_cells import PLAIN_DECIMAL
from app.core.study_limits import PLANNING_LIMITS
from app.schemas.choice_coverage import NotAChoice
from app.schemas.common import JsonInteger, ResponseModel
from app.schemas.experiments import LongText, Program

FactorKindInput = Literal["numeric", "categorical"]
ConditionKindInput = Literal["planned", "recorded"]
SampleRoleInput = Literal["treatment", "control", "blank"]
DesignRoleInput = Literal["factorial", "center_point", "validation", "unspecified"]
ReplicateKindInput = Literal["independent", "grouped", "unspecified"]
TreatmentKind = Literal[
    "planned", "incomplete_planned_values", "retired_unit", "no_binding", "reference_run"
]


class TreatmentFactorValue(ResponseModel):
    """A current planned value and the immutable factor definition it uses."""

    factor_id: UUID
    factor_version_id: UUID
    factor_name: str
    value_numeric: str | None
    value_categorical: str | None
    unit_id: UUID | None
    unit_symbol: str | None
    dimensionless: bool


class TreatmentRead(ResponseModel):
    """A comparison group or a run that stands alone for the stated reason."""

    id: str
    label: str
    kind: TreatmentKind
    factor_values: list[TreatmentFactorValue]
    run_ids: list[UUID]


class TreatmentListResponse(OffsetPage):
    """One page of an experiment's comparison groups."""

    paging_after = "treatments"
    treatments: list[TreatmentRead]


def stored_decimal(value: str | None, what: str) -> str | None:
    """Return the fixed-point text of a decimal the NUMERIC(38, 18) columns store exactly.

    Raises:
        ValueError: The text is not a plain decimal, or it needs more than 38 digits or
            18 fractional places; the message starts with ``what``.
    """
    if value is None:
        return None
    if not PLAIN_DECIMAL.fullmatch(value):
        raise ValueError(f"{what} must be decimal strings")
    try:
        decimal = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError("Invalid decimal") from exc
    _, digits, exponent = decimal.as_tuple()
    if not isinstance(exponent, int):
        raise ValueError(f"{what} must be finite")
    fractional = max(-exponent, 0)
    if fractional > 18 or max(len(digits) + exponent, 0) + fractional > 38:
        raise ValueError(f"{what} allow 38 digits and 18 fractional places")
    return format(decimal, "f")


class FactorUpsert(BaseModel):
    """Create a factor or patch its current immutable definition content."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    id: UUID | None = None
    name: str | MISSING = Field(MISSING, min_length=1, max_length=120)
    kind: FactorKindInput | MISSING = MISSING
    position: JsonInteger[Annotated[int, Field(ge=1, le=2147483647, strict=True)]] | MISSING = (
        MISSING
    )
    unit_id: UUID | None = None
    dimensionless: StrictBool | MISSING = MISSING
    levels: list[Annotated[str, Field(min_length=1, max_length=120)]] | None = Field(
        None, min_length=1, max_length=100
    )

    @model_validator(mode="after")
    def validate_required_values(self) -> "FactorUpsert":
        """Require complete new identities and reject clearing required metadata."""
        if self.id is None and any(
            getattr(self, field) is MISSING for field in ("name", "kind", "position")
        ):
            raise ValueError("New factors require name, kind and position")
        if self.levels is not None and len(set(self.levels)) != len(self.levels):
            raise ValueError("Factor levels must be unique")
        return self


class RetireDesignItem(BaseModel):
    """Retire an existing definition or unit while retaining its evidence."""

    model_config = ConfigDict(extra="forbid")
    id: Annotated[UUID, NotAChoice("Identifies the response to retire.")]
    retire: Annotated[Literal[True], NotAChoice("Requests a lifecycle action.")]

    @field_validator("retire", mode="before")
    @classmethod
    def validate_explicit_retirement(cls, value: object) -> Literal[True]:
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
    position: JsonInteger[Annotated[int, Field(ge=1, le=2147483647, strict=True)]] | MISSING = (
        MISSING
    )
    sample_role: SampleRoleInput | MISSING = MISSING
    design_role: DesignRoleInput | MISSING = MISSING
    replicate_kind: ReplicateKindInput | MISSING = MISSING
    block_label: Program = None
    whole_plot_label: Program = None
    replicate_group: Program = None
    placement: Program = None
    note: LongText = None

    @model_validator(mode="after")
    def validate_required_values(self) -> "UnitUpsert":
        """Require an explicit role for a new unit and preserve required fields."""
        if self.id is None and (self.position is MISSING or self.sample_role is MISSING):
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
        return stored_decimal(value, "Numeric values")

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
    def validate_explicit_clear(cls, value: object) -> Literal[True]:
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


class FactorListResponse(OffsetPage):
    """Bounded factor discovery including retained retired definitions."""

    paging_after = "factors"
    factors: list[FactorRead]


class PlannedUnitRead(BaseModel):
    """One planned unit with retained role, placement and current execution identity."""

    model_config = ConfigDict(from_attributes=True)
    id: UUID
    current_run_id: UUID | None
    confirmation_status: Literal["awaiting_run", "bound", "closed"] | MISSING = MISSING
    label: str | None
    position: int
    sample_role: str
    design_role: str
    replicate_kind: str
    block_label: str | None
    whole_plot_label: str | None = Field(default=None, exclude_if=lambda value: value is None)
    replicate_group: str | None
    placement: str | None
    note: str | None
    retired_at: datetime | None


class UnitListResponse(OffsetPage):
    """Bounded planned-unit page including retained retired slots."""

    paging_after = "units"
    units: list[PlannedUnitRead]


class ConditionRead(BaseModel):
    """Current typed assignment pinned to the definition used by its author."""

    id: UUID
    unit_id: UUID
    binding_id: UUID | None = Field(default=None, exclude_if=lambda value: value is None)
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


class ConditionListResponse(OffsetPage):
    """Bounded current assignment page with planned and recorded values kept distinct."""

    paging_after = "assignments"
    assignments: list[ConditionRead]
