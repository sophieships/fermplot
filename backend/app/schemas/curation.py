"""Pydantic schemas for curation correction APIs."""

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from app.core.listing import OffsetPage
from app.schemas.common import CommandReceiptRead
from app.services.run_data_revisions import RunDataRevision

CurationActionType = Literal[
    "mark_invalid",
    "mark_suspect",
    "restore_quality",
    "add_deviation_note",
    "edit_value",
    "remap_metric",
    "reverse_action",
]
CurationActionStatus = Literal["applied", "reversed", "failed"]
CurationReplayOutcome = Literal["replayed", "orphaned"]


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
    # measurements.value_numeric must be finite; rejecting here names the field (#649).
    value_numeric: Annotated[float, Field(allow_inf_nan=False)] | None = None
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


class MetricRemapRequest(BaseModel):
    """Request body for remapping one persisted metric mapping."""

    measurement_type_code: str = Field(..., min_length=1)
    reason: str = Field(..., min_length=1)
    unit_id: UUID | None = None
    unit_symbol: str | None = Field(default=None, min_length=1)
    clear_unit: bool = False
    confirm_mapping: bool = True

    @model_validator(mode="after")
    def _require_one_unit_selector(self) -> "MetricRemapRequest":
        unit_selectors = [
            self.unit_id is not None,
            self.unit_symbol is not None,
            self.clear_unit,
        ]
        if sum(unit_selectors) > 1:
            raise ValueError("Use only one of unit_id, unit_symbol, or clear_unit")
        return self


class DataSourceColumnMetricRemapRequest(MetricRemapRequest):
    """Request body for remapping a source column without a mapping ID."""

    column_name: str = Field(..., min_length=1)


class ReverseActionRequest(BaseModel):
    """Request body for reversing a curation action."""

    reason: str = Field(..., min_length=1)


class CurationActionResponse(BaseModel):
    """Curation action returned by correction endpoints."""

    id: UUID
    action_type: CurationActionType
    status: CurationActionStatus
    replay_outcome: CurationReplayOutcome | None = None
    actor: str
    reason: str | None = None
    note: str | None = None
    affected_count: int = Field(ge=0)
    affected_measurement_ids: list[UUID]
    target_identity: list[dict[str, Any]] | None = None
    selection_query: dict[str, Any] | None = None
    before_state: dict[str, Any] | None = None
    after_state: dict[str, Any] | None = None
    audit_target_metadata: dict[str, Any] | None = None
    reversed_action_id: UUID | None = None
    reversed_by_action_id: UUID | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class CurationActionListResponse(OffsetPage):
    """Paginated list of curation actions for one run."""

    paging_after = "run_id"
    run_id: UUID
    total: int = Field(ge=0)
    limit: int = Field(ge=1)
    offset: int = Field(ge=0)
    actions: list[CurationActionResponse]


class CurationMetric(BaseModel):
    """One metric of a run and how many of its rows a curation write can target."""

    id: UUID
    label: str
    count: int = Field(ge=1)


class CurationMetricListResponse(BaseModel):
    """The metrics of one run that have curatable rows."""

    metrics: list[CurationMetric]


class CurationMutationResponse(CurationActionResponse):
    """Correction result paired with each changed run's new revision."""

    run_data_revisions: list[RunDataRevision]


class CurationJobResultRead(BaseModel):
    """The single-attempt ingestion job a remap or a remap reversal queued."""

    kind: Literal["ingestion_job"]
    id: UUID


class CurationJobReceiptRead(CommandReceiptRead[CurationJobResultRead]):
    """Receipt of a queued remap; ``GET /api/ingestions/{id}`` reports the job it names."""
