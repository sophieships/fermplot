"""Review and confirmation of changes to a run's imported files."""

from datetime import datetime
from typing import Literal, Self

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
    cleared_samples: int = 0
    cleared_fields: list[str] = []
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

    def with_cleared_fields(self, count: int, fields: list[str]) -> Self:
        return self.model_copy(update={"cleared_samples": count, "cleared_fields": fields})


class SourceReview(BaseModel):
    impact: SourceImpact
    review: str
