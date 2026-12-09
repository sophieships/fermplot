"""Explicit execution binding and reasoned unassignment command contracts."""

from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic_core import PydanticCustomError

from app.core.study_limits import PLANNING_LIMITS
from app.schemas.common import JsonInteger
from app.schemas.experiment_design import DesignRoleInput, ReplicateKindInput, SampleRoleInput
from app.schemas.experiments import LongText, Program


class BoundUnitCreate(BaseModel):
    """A newly authored planned slot supplied with an execution binding."""

    model_config = ConfigDict(extra="forbid")
    label: Program = None
    position: JsonInteger[Annotated[int, Field(ge=1, le=2147483647, strict=True)]] | None = None
    sample_role: SampleRoleInput
    design_role: DesignRoleInput = "unspecified"
    replicate_kind: ReplicateKindInput = "unspecified"
    block_label: Program = None
    whole_plot_label: Program = None
    replicate_group: Program = None
    placement: Program = None
    note: LongText = None


class ExecutionBinding(BaseModel):
    """Bind a visible run to exactly one existing or newly authored unit."""

    model_config = ConfigDict(extra="forbid")
    run_id: UUID
    unit_id: UUID | None = None
    unit: BoundUnitCreate | None = None

    @model_validator(mode="after")
    def validate_destination(self) -> "ExecutionBinding":
        """Require one explicit destination without silently selecting a slot."""
        if (self.unit_id is None) == (self.unit is None):
            raise ValueError("Exactly one existing or new unit is required")
        return self


class ExecutionBindingBatch(BaseModel):
    """Atomic execution assignments, bounded by the planned-unit limit."""

    model_config = ConfigDict(extra="forbid")
    bindings: list[ExecutionBinding] = Field(
        min_length=1, max_length=PLANNING_LIMITS["planned_units"]
    )


class ExecutionUnassign(BaseModel):
    """Unbind an execution with an explanation, preserving all scientific data."""

    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=1, max_length=2000)

    @field_validator("reason")
    @classmethod
    def _trim_reason(cls, value: str) -> str:
        reason = value.strip()
        if not reason:
            raise PydanticCustomError(
                "string_too_short",
                "String should have at least {min_length} character",
                {"min_length": 1},
            )
        return reason
