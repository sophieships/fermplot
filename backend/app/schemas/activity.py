"""Pydantic schemas for workspace activity aggregates."""

from datetime import date, datetime

from pydantic import BaseModel, Field


class ActivityDay(BaseModel):
    """Runs created and ingestion jobs started on one UTC calendar day."""

    day: date
    runs: int = Field(ge=0)
    ingestions: int = Field(ge=0)


class ActivityResponse(BaseModel):
    """Dense per-day counts covering the whole requested window."""

    since: datetime
    until: datetime
    days: list[ActivityDay]
