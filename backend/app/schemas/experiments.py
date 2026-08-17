"""Pydantic schemas for the read-only experiments API."""

from datetime import datetime
from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel, Field

# The only two values the model documents (`Experiment.status`,
# `app/models/domain.py`). Constraining the *filter* to them turns a typo into a 422
# instead of a silently empty page.
ExperimentStatusFilter = Literal["active", "archived"]


class ExperimentRead(BaseModel):
    """One workspace experiment with the number of runs grouped under it."""

    id: UUID
    name: str
    description: Optional[str] = None
    # Read as a bare string, not the filter Literal: `experiments.status` is a
    # `varchar(20)` with no CHECK constraint, so a row written outside this API can hold a
    # value this release has not heard of, and serializing it must not 500.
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
