"""Atomic multi-experiment moves with explicit homes, destinations and revisions."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool

from app.schemas.experiment_lifecycle import Reason
from app.schemas.experiment_membership import ExecutionBinding
from app.schemas.experiments import Revision


class ExecutionMove(ExecutionBinding):
    """Move one stopped execution from its declared home to an explicit planned slot."""

    expected_home_experiment_id: UUID | None = Field(...)
    experiment_id: UUID
    acknowledge_reference_removal: StrictBool = False


class ExecutionMoveBatch(BaseModel):
    """One atomic reasoned move with every participating parent's expected revision."""

    model_config = ConfigDict(extra="forbid")
    reason: Reason
    moves: list[ExecutionMove] = Field(min_length=1, max_length=500)
    expected_revisions: dict[UUID, Annotated[Revision, Field(max_length=19)]] | None = Field(
        None, max_length=1000
    )


class MoveExperimentReference(BaseModel):
    """Original result revisions of one participating parent."""

    id: UUID
    record_revision: Revision
    context_revision: Revision


class MoveResultRead(BaseModel):
    """Stable multi-parent result references in deterministic UUID order."""

    kind: Literal["experiment_move"] = "experiment_move"
    id: UUID
    experiments: list[MoveExperimentReference]


class MoveCommandReceiptRead(BaseModel):
    """Reference-only move receipt shared by the first response and authorized replay."""

    receipt_id: UUID
    operation: str
    idempotency_key: str
    status_code: int
    committed_at: datetime
    result: MoveResultRead
