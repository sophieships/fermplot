"""Pydantic schemas for run-centric API endpoints."""

from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from app.core.timezone import validate_iana_timezone


class RunSummary(BaseModel):
    """Summary information for a run in list views."""

    id: str
    name: str
    status: str
    timezone: Optional[str] = None
    run_start_ts_utc: Optional[datetime] = None
    run_end_ts_utc: Optional[datetime] = None
    created_at: datetime
    experiment_id: Optional[str] = None


class RunDetail(BaseModel):
    """Detailed run information including metadata."""

    id: str
    name: str
    description: Optional[str] = None
    status: str
    timezone: Optional[str] = None
    run_start_ts_utc: Optional[datetime] = None
    run_end_ts_utc: Optional[datetime] = None
    run_metadata: Optional[dict[str, Any]] = Field(default=None, alias="metadata")
    experiment_id: Optional[str] = None
    created_at: datetime
    updated_at: datetime

    model_config = {"populate_by_name": True}


class RunListResponse(BaseModel):
    """Paginated list of runs."""

    runs: list[RunSummary]
    total: int
    limit: int
    offset: int


class RunDataVariable(BaseModel):
    """Sparse time series data for a single variable within a run."""

    variable_name: str
    variable_display_name: str
    unit: Optional[str] = None
    times: list[float]
    values: list[Optional[float]]

    @model_validator(mode="after")
    def _validate_series_lengths(self) -> "RunDataVariable":
        if len(self.times) != len(self.values):
            raise ValueError("times and values must have the same length")
        if self.times != sorted(self.times):
            raise ValueError("times must be sorted in ascending order")
        return self


class RunDataResponse(BaseModel):
    """Run time-series response with global and per-variable time grids."""

    run_id: str
    run_name: str
    unified_time: list[float]
    variables: list[RunDataVariable]
    metadata: Optional[dict[str, Any]] = None

    @model_validator(mode="after")
    def _validate_variable_times(self) -> "RunDataResponse":
        if self.unified_time != sorted(set(self.unified_time)):
            raise ValueError("unified_time must be sorted and unique")

        unified_times = set(self.unified_time)
        for variable in self.variables:
            missing_times = set(variable.times) - unified_times
            if missing_times:
                missing = ", ".join(str(time_point) for time_point in sorted(missing_times))
                raise ValueError(
                    f"{variable.variable_name} times must exist in unified_time: {missing}"
                )
        return self


class RunEventSummary(BaseModel):
    """Summary of a run event."""

    id: str
    event_type: str
    event_ts_utc: Optional[datetime] = None
    time_source: str
    description: Optional[str] = None
    created_at: datetime
    created_by: Optional[str] = None


class RunEventCreate(BaseModel):
    """Schema for creating a new run event."""

    event_type: str
    event_ts_utc: Optional[datetime] = None
    event_ts_raw: Optional[str] = None
    time_source: str = "manual"
    timezone: Optional[str] = None
    description: Optional[str] = None
    metadata: Optional[dict[str, Any]] = None

    @field_validator("timezone")
    @classmethod
    def _validate_timezone(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return value
        validate_iana_timezone(value)
        return value


class RunEventsResponse(BaseModel):
    """List of events for a run."""

    run_id: str
    events: list[RunEventSummary]
    total: int
