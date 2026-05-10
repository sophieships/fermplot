"""Pydantic schemas for curation correction APIs."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

CurationActionType = Literal[
    "mark_invalid",
    "mark_suspect",
    "restore_quality",
    "add_deviation_note",
    "edit_value",
    "reverse_action",
]
CurationActionStatus = Literal["applied", "reversed"]


class MeasurementSelectionRequest(BaseModel):
    """Request body for correction actions that select curated measurements."""

    measurement_ids: list[UUID] = Field(..., min_length=1)
    reason: str = Field(..., min_length=1)
    selection_query: dict[str, Any] | None = None

    @model_validator(mode="after")
    def _dedupe_measurement_ids(self) -> "MeasurementSelectionRequest":
        self.measurement_ids = list(dict.fromkeys(self.measurement_ids))
        return self


class DeviationNoteRequest(BaseModel):
    """Request body for ledger-only deviation notes."""

    measurement_ids: list[UUID] = Field(..., min_length=1)
    note: str = Field(..., min_length=1)
    reason: str | None = Field(default=None, min_length=1)
    selection_query: dict[str, Any] | None = None

    @model_validator(mode="after")
    def _dedupe_measurement_ids(self) -> "DeviationNoteRequest":
        self.measurement_ids = list(dict.fromkeys(self.measurement_ids))
        return self


class EditValueRequest(BaseModel):
    """Request body for editing one curated measurement value."""

    reason: str = Field(..., min_length=1)
    value_numeric: float | None = None
    value_text: str | None = None
    value_json: dict[str, Any] | list[Any] | None = None

    @model_validator(mode="after")
    def _require_one_value(self) -> "EditValueRequest":
        populated = [
            value
            for value in (self.value_numeric, self.value_text, self.value_json)
            if value is not None
        ]
        if len(populated) != 1:
            raise ValueError("Exactly one value field must be provided")
        return self


class ReverseActionRequest(BaseModel):
    """Request body for reversing a curation action."""

    reason: str = Field(..., min_length=1)


class CurationActionResponse(BaseModel):
    """Curation action returned by correction endpoints."""

    id: UUID
    action_type: CurationActionType
    status: CurationActionStatus
    actor: str
    reason: str | None = None
    note: str | None = None
    affected_count: int = Field(ge=0)
    affected_measurement_ids: list[UUID]
    selection_query: dict[str, Any] | None = None
    before_state: dict[str, Any] | None = None
    after_state: dict[str, Any] | None = None
    audit_target_metadata: dict[str, Any] | None = None
    reversed_action_id: UUID | None = None
    reversed_by_action_id: UUID | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class CurationActionListResponse(BaseModel):
    """Paginated list of curation actions for one run."""

    run_id: UUID
    total: int = Field(ge=0)
    actions: list[CurationActionResponse]
    has_more: bool
