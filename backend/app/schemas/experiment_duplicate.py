"""Explicit follow-up study creation from a selected planned design."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool

from app.core.study_limits import PLANNING_LIMITS
from app.schemas.experiments import ExperimentTypeInput, Name


class ExperimentDuplicate(BaseModel):
    """Create an unexecuted follow-up with optional selected units and references."""

    model_config = ConfigDict(extra="forbid")
    name: Name
    experiment_type: ExperimentTypeInput | None = None
    unit_ids: list[UUID] | None = Field(
        None, min_length=1, max_length=PLANNING_LIMITS["planned_units"]
    )
    sample_role_overrides: dict[UUID, Literal["treatment", "control", "blank"]] = Field(
        default_factory=dict, max_length=PLANNING_LIMITS["planned_units"]
    )
    copy_references: StrictBool = False
    owner_membership_id: UUID | None = None
