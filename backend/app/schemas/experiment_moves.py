"""Atomic multi-experiment moves with explicit homes, destinations and revisions."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool

from app.core.study_limits import PLANNING_LIMITS
from app.schemas.common import CommandReceiptRead, ResponseModel, Revision
from app.schemas.experiment_lifecycle import Reason
from app.schemas.experiment_membership import ExecutionBinding


class ExecutionMove(ExecutionBinding):
    """Move one stopped execution from its declared home to an explicit planned slot."""

    expected_home_experiment_id: UUID | None = Field(...)
    experiment_id: UUID
    acknowledge_reference_removal: StrictBool = False


class ExecutionMoveBatch(BaseModel):
    """One atomic reasoned move with every participating parent's expected revision."""

    model_config = ConfigDict(extra="forbid")
    reason: Reason
    moves: list[ExecutionMove] = Field(min_length=1, max_length=PLANNING_LIMITS["planned_units"])
    expected_revisions: dict[UUID, Annotated[Revision, Field(max_length=19)]] | None = Field(
        None, max_length=1000
    )


class MoveExperimentReference(BaseModel):
    """Original result revisions of one participating parent."""

    id: UUID
    record_revision: Revision
    context_revision: Revision


class MoveResultRead(ResponseModel):
    """Stable multi-parent result references in deterministic UUID order."""

    kind: Literal["experiment_move"] = "experiment_move"
    id: UUID
    experiments: list[MoveExperimentReference]


class MoveCommandReceiptRead(CommandReceiptRead[MoveResultRead]):
    """Reference-only move receipt shared by the first response and authorized replay."""
