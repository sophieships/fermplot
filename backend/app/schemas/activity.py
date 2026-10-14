"""Pydantic schemas for recent workspace activity."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class ActivityEvent(BaseModel):
    """Runs added or analyses run in one burst; a single row carries its run and label."""

    kind: Literal["runs", "analyses"]
    count: int = Field(ge=1)
    latest_at: datetime
    earliest_at: datetime
    run_id: str | None
    label: str | None


class ActivityResponse(BaseModel):
    """Newest events first."""

    events: list[ActivityEvent]
