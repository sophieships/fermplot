"""Explicit lifecycle commands and retained completion milestone representations."""

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictBool,
    TypeAdapter,
    model_validator,
)

from app.core.digests import ASCII_SPACED, canonical_bytes
from app.core.listing import OffsetPage
from app.schemas.common import Closed, ResponseModel, Revision
from app.schemas.experiments import _trim
from app.schemas.prepared_study import PreparedStudy
from app.schemas.study_effects import EffectsCaptureRead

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
    """Classify an imported lifecycle explicitly without inventing a milestone time."""

    model_config = ConfigDict(extra="forbid")
    action: Literal["classify_legacy"]
    reason: Reason
    target_status: Literal["planned", "active", "completed", "archived"]
    archived_from_status: Literal["planned", "active", "completed"] | None = None

    @model_validator(mode="after")
    def require_restore_status_for_archive(self) -> "ClassifyLegacyExperiment":
        """Take a restore status exactly when the classification archives the study."""
        if (self.target_status == "archived") != (self.archived_from_status is not None):
            raise ValueError("An archived classification names the status it restores to")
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


class CompletionUnavailableManifest(Closed, ResponseModel):
    """The original unavailable response manifest retained by R1 milestones."""

    schema_version: Literal[1] = 1
    availability: Literal["responses_unavailable"] = "responses_unavailable"
    responses: list[None] = Field(default_factory=list, max_length=0)


CompletionIncompleteReason = Literal[
    "no_response_definitions",
    "unexecuted_units",
    "uncomputed_response",
    "unavailable_response",
    "stale_response",
    "non_value_response",
]


class CompletionPreparedManifestV2(Closed, ResponseModel):
    """Complete frozen study context and exact retained outcomes at completion."""

    schema_version: Literal[2] = 2
    availability: Literal["prepared"] = "prepared"
    acknowledge_incomplete: bool
    incomplete_reasons: list[CompletionIncompleteReason]
    matrix: PreparedStudy


class CompletionEffectsOutcome(Closed):
    """A pinned fit or the reason the read supplied no fit."""

    response_id: UUID
    capture_id: UUID | None = None
    refusal: str | None = None

    @model_validator(mode="after")
    def one_outcome(self) -> "CompletionEffectsOutcome":
        """Require one of a capture and a refusal."""
        if (self.capture_id is None) == (self.refusal is None):
            raise ValueError("Provide exactly one capture or refusal")
        return self


class CompletionPreparedManifest(Closed, ResponseModel):
    """Prepared completion evidence with an Effects outcome for each response."""

    schema_version: Literal[3] = 3
    availability: Literal["prepared"] = "prepared"
    acknowledge_incomplete: bool
    incomplete_reasons: list[CompletionIncompleteReason]
    matrix: PreparedStudy
    effects: list[CompletionEffectsOutcome]

    @model_validator(mode="after")
    def one_effects_outcome_per_response(self) -> "CompletionPreparedManifest":
        """Match the frozen matrix response identities and order."""
        if [item.response_id for item in self.effects] != [
            item.id for item in self.matrix.responses
        ]:
            raise ValueError("Effects outcomes must match the matrix responses")
        return self


CompletionResponseManifest = Annotated[
    CompletionUnavailableManifest | CompletionPreparedManifestV2 | CompletionPreparedManifest,
    Field(discriminator="schema_version"),
]

_COMPLETION_MANIFEST = TypeAdapter(CompletionResponseManifest)


def read_completion_manifest(document: dict[str, Any]) -> CompletionResponseManifest:
    """Read a stored completion with the current replicate labels in its matrix."""
    manifest = _COMPLETION_MANIFEST.validate_json(canonical_bytes(document, ASCII_SPACED))
    if isinstance(manifest, CompletionUnavailableManifest):
        return manifest
    rows = []
    for row in manifest.matrix.rows:
        unit = row.unit
        if unit is not None and unit.replicate_kind != unit.current_replicate_kind:
            unit = unit.model_copy(update={"replicate_kind": unit.current_replicate_kind})
            row = row.model_copy(update={"unit": unit})
        rows.append(row)
    return manifest.model_copy(update={"matrix": manifest.matrix.model_copy(update={"rows": rows})})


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
    effects_captures: list[EffectsCaptureRead]


class CompletionSnapshotList(OffsetPage):
    """Bounded milestone page ordered by resulting record revision descending."""

    paging_after = "snapshots"
    snapshots: list[CompletionSnapshotRead]
