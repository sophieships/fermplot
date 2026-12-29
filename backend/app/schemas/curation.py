"""Pydantic schemas for curation correction APIs."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.listing import OffsetPage
from app.models.domain import OrphanReason, ReplayOutcome
from app.schemas.audit import ChangeReasonPayload
from app.schemas.common import CommandReceiptRead, FiniteNumber, JsonInteger, ResponseModel
from app.schemas.data_revision import RunDataRevision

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


class PointAddress(BaseModel):
    """The source cell of one stored point: a row of a column of a data source's file."""

    model_config = ConfigDict(frozen=True)

    data_source_id: UUID
    column_name: str = Field(..., min_length=1, max_length=255)
    row_index: JsonInteger = Field(..., ge=0, le=2_147_483_647)


class MeasurementSelectionRequest(ChangeReasonPayload):
    """Request body for correction actions that select stored points."""

    points: list[PointAddress] = Field(..., min_length=1)
    reason: str = Field(..., min_length=1)
    selection_query: dict[str, Any] | None = None

    @model_validator(mode="after")
    def _dedupe_points(self) -> "MeasurementSelectionRequest":
        self.points = list(dict.fromkeys(self.points))
        return self


class DeviationNoteRequest(ChangeReasonPayload):
    """Request body for ledger-only deviation notes."""

    points: list[PointAddress] = Field(..., min_length=1)
    note: str = Field(..., min_length=1)
    reason: str | None = Field(default=None, min_length=1)
    selection_query: dict[str, Any] | None = None

    @model_validator(mode="after")
    def _dedupe_points(self) -> "DeviationNoteRequest":
        self.points = list(dict.fromkeys(self.points))
        return self


class EditValueRequest(ChangeReasonPayload):
    """Request body for editing the value of one stored point.

    ``measurement_type_id`` and ``unit`` are the ones the listing gave for the point, so
    the edit is refused when the point's column has since been given another metric or unit.
    """

    point: PointAddress
    measurement_type_id: UUID
    unit: str | None
    reason: str = Field(..., min_length=1)
    value_numeric: FiniteNumber


class MetricRemapRequest(ChangeReasonPayload):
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


class ReverseActionRequest(ChangeReasonPayload):
    """Request body for reversing a curation action."""

    reason: str = Field(..., min_length=1)


class CurationReplayOutcomeRead(BaseModel):
    """A curation action's outcome on the latest reprocess of one data source it targets."""

    data_source_id: UUID
    outcome: ReplayOutcome
    orphan_reason: OrphanReason | None


class CurationActionResponse(ResponseModel):
    """Curation action returned by correction endpoints.

    ``replay_outcomes`` holds one outcome per data source reprocessed while the action was
    applied, in ``data_source_id`` order, and is empty when none was.
    """

    id: UUID
    action_type: CurationActionType
    status: CurationActionStatus
    replay_outcomes: list[CurationReplayOutcomeRead]
    actor: str
    reason: str | None = None
    note: str | None = None
    affected_count: int = Field(ge=0)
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
    """One metric of a run and how many of its points a curation write can target."""

    id: UUID
    label: str
    count: int = Field(ge=1)


class CurationMetricListResponse(BaseModel):
    """The metrics of one run that hold stored points."""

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
