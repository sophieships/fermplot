"""Review and confirmation of changes to a run's imported files."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.schemas.audit import ChangeReasonPayload


class SourceChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["remove", "restore"]


class ConfirmSourceChange(SourceChange, ChangeReasonPayload):
    review: str


class SourceImpact(BaseModel):
    run_name: str
    revision: str
    readings: int
    samples: int
    results: int
    empty_metrics: list[str]
    notes: int
    pins: int
    events: int
    mappings: int
    alignments: int
    gas_bindings: list[str]
    corrections: int
    exclusions: int
    retained_results: int
    reports: list[str]
    origin_before: datetime | None
    origin_after: datetime | None


class SourceReview(BaseModel):
    impact: SourceImpact
    review: str
