"""Pydantic schemas for the read-only experiments API."""

from datetime import datetime
from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel, Field

ExperimentStatusFilter = Literal["active", "archived"]


class ExperimentRead(BaseModel):
    """One workspace experiment with the number of runs grouped under it."""

    id: UUID
    name: str
    description: Optional[str] = None
    # A bare str, not the filter Literal: `experiments.status` has no CHECK
    # constraint, and serializing an unknown value must not 500.
    status: str
    run_count: int = Field(ge=0)
    created_at: datetime
    updated_at: datetime


class ExperimentListResponse(BaseModel):
    """Paginated list of workspace experiments."""

    experiments: list[ExperimentRead]
    total: int
    limit: int
    offset: int
