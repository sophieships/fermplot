"""Review and confirmation of changes to a run's imported files."""

from datetime import datetime
from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.audit import ChangeReasonPayload


class SourceChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["remove", "restore", "replace", "keep_both", "move", "reread"]
    profile_revision_id: UUID | None = None
    timezone: str | None = Field(None, min_length=1, max_length=64)
    destination_id: UUID | None = None
    new_run_name: str | None = Field(None, min_length=1, max_length=255)
    staged_file_id: UUID | None = None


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
    filename: str | None = None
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


class ChangedReading(BaseModel):
    column: str
    time: str
    old: float | None
    new: float | None


class VersionComparison(BaseModel):
    same: int
    added: int
    missing: int
    changed_count: int
    changed: list[ChangedReading]
    left_behind: list[str]


class SourceReview(BaseModel):
    queued: bool = False
    linked: list[SourceImpact] = []
    revised: list[SourceImpact] = []
    displaced: list[SourceImpact] = []
    replacement: SourceImpact | None = None
    destination: SourceImpact | None = None
    comparison: VersionComparison | None = None
    impact: SourceImpact
    review: str
