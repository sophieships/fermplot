"""Explicit lifecycle commands and retained completion milestone representations."""

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StrictBool, model_validator

from app.core.listing import OffsetPage
from app.schemas.common import Closed, Revision
from app.schemas.experiments import _trim
from app.schemas.prepared_study import PreparedStudy

Reason = Annotated[str, Field(min_length=1, max_length=2000), BeforeValidator(_trim)]
Conclusion = Annotated[str, Field(min_length=1, max_length=20000), BeforeValidator(_trim)]


class StartExperiment(BaseModel):
    """Explicitly start a planned study without requiring measured executions."""

    model_config = ConfigDict(extra="forbid")
    action: Literal["start"]


class CompleteExperiment(BaseModel):
    """Record a conclusion, acknowledging any incomplete prepared response evidence."""

    model_config = ConfigDict(extra="forbid")
    action: Literal["complete"]
    conclusion: Conclusion
    acknowledge_incomplete: StrictBool = False
    reason: Reason | None = None


class ReasonedTransition(BaseModel):
    """Reopen or archive a retained study with an authored reason."""

    model_config = ConfigDict(extra="forbid")
    action: Literal["reopen", "archive"]
    reason: Reason


class RestoreExperiment(BaseModel):
    """Restore a study, explicitly classifying an unknown historical archive state."""

    model_config = ConfigDict(extra="forbid")
    action: Literal["restore"]
    reason: Reason
    restore_as: Literal["planned", "active"] | None = None


class ClassifyLegacyExperiment(BaseModel):
    """Classify an imported lifecycle; a completed one records its completion as of now."""

    model_config = ConfigDict(extra="forbid")
    action: Literal["classify_legacy"]
    reason: Reason
    target_status: Literal["planned", "active", "completed", "archived"]
    archived_from_status: Literal["planned", "active", "completed"] | None = None
    conclusion: Conclusion | None = None
    acknowledge_incomplete: StrictBool = False

    @model_validator(mode="after")
    def require_target_fields(self) -> "ClassifyLegacyExperiment":
        """Take a restore status only for an archive and a conclusion only for a completion."""
        if (self.target_status == "archived") != (self.archived_from_status is not None):
            raise ValueError("An archived classification names the status it restores to")
        concluded = "completed" in (self.target_status, self.archived_from_status)
        if concluded != (self.conclusion is not None):
            raise ValueError("A completed classification requires a conclusion")
        if self.acknowledge_incomplete and not concluded:
            raise ValueError("Only a completed classification acknowledges incomplete evidence")
        return self


ExperimentTransition = Annotated[
    StartExperiment
    | CompleteExperiment
    | ReasonedTransition
    | RestoreExperiment
    | ClassifyLegacyExperiment,
    Field(discriminator="action"),
]


class CompletionSnapshotRead(BaseModel):
    """Immutable milestone metadata with stable evidence references."""

    id: UUID
    experiment_id: UUID
    record_revision: Revision
    context_revision: Revision
    conclusion: str
    change_id: UUID
    receipt_id: UUID
    actor: str
    actor_principal_id: UUID
    reason: str | None
    digest: str
    created_at: datetime


class CompletionUnavailableManifest(Closed):
    """The original unavailable response manifest retained by R1 milestones."""

    schema_version: Literal[1] = 1
    availability: Literal["responses_unavailable"] = "responses_unavailable"
    responses: list[None] = Field(default_factory=list, max_length=0)


CompletionIncompleteReason = Literal[
    "no_response_definitions", "unexecuted_units", "uncomputed_response",
    "unavailable_response", "stale_response", "non_value_response",
]


class CompletionPreparedManifest(Closed):
    """Complete frozen study context and exact retained outcomes at completion."""

    schema_version: Literal[2] = 2
    availability: Literal["prepared"] = "prepared"
    acknowledge_incomplete: bool
    incomplete_reasons: list[CompletionIncompleteReason]
    matrix: PreparedStudy


CompletionResponseManifest = Annotated[
    CompletionUnavailableManifest | CompletionPreparedManifest,
    Field(discriminator="schema_version"),
]


class CompletionScalarPinRead(BaseModel):
    """Immutable scalar lineage belonging to this completion and response/run pair."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)
    snapshot_id: UUID
    response_id: UUID
    run_id: UUID
    spec_version_id: UUID
    analysis_run_id: UUID
    analysis_result_id: UUID
    input_manifest_id: UUID


class CompletionScalarPinPage(OffsetPage):
    """Bounded evidence discovery in stable run and response identity order."""

    model_config = ConfigDict(extra="forbid")
    paging_after = "pins"
    pins: list[CompletionScalarPinRead]


class CompletionSnapshotDetail(CompletionSnapshotRead):
    """The exact retained scientific context and explicit response availability manifest."""

    context: dict[str, Any]
    response_manifest: CompletionResponseManifest
    scalar_pins: CompletionScalarPinPage


class CompletionSnapshotList(OffsetPage):
    """Bounded milestone page ordered by resulting record revision descending."""

    paging_after = "snapshots"
    snapshots: list[CompletionSnapshotRead]
