"""Authored analysis plan documents, revision commands and history responses."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field, JsonValue

from app.core.listing import OffsetPage
from app.schemas.common import ClosedStrict, Digest, ResponseModel

type PrimaryQuestion = Literal["difference_from_control", "best_condition"]
type EffectsModel = Literal["main_effects", "two_factor_interactions"]


class AnalysisPlanV1(ClosedStrict):
    """Experiment-wide analysis declarations in their canonical document form."""

    schema_version: int = Field(ge=1, le=1)
    primary_question: PrimaryQuestion | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    effects_model: EffectsModel | None = Field(default=None, exclude_if=lambda value: value is None)


class AnalysisPlanRevise(ClosedStrict):
    """Replace the authored document and optionally adopt the current conventions."""

    document: AnalysisPlanV1
    convention_version: int | None = None
    correction: bool = False
    correction_evidence: str | None = None
    reason: str | None = None


class AnalysisPlanFieldChange(ResponseModel):
    """A field's previous and new values at a JSON Pointer."""

    path: str
    before: JsonValue
    after: JsonValue


class AnalysisPlanResultEvidence(ResponseModel):
    """Time and count of the published results of one response at the revision."""

    first_result_at: datetime
    result_count: int


class AnalysisPlanRevisionRead(ResponseModel):
    """One immutable analysis plan revision with its provenance and changes."""

    id: UUID
    revision: int
    document: AnalysisPlanV1
    document_digest: Digest
    convention_version: int
    cause: Literal["first_use", "revision"]
    first_use_operation: str | None
    after_results: bool
    results_evidence: dict[UUID, AnalysisPlanResultEvidence]
    correction: bool
    correction_evidence: str | None
    reason: str | None
    changed_fields: list[AnalysisPlanFieldChange]
    actor: str
    actor_principal_id: UUID | None
    created_at: datetime


class EffectsModelSuggestion(ClosedStrict):
    """The default Effects model and what the design units support."""

    model: EffectsModel
    reason: Literal["screening_design", "supports_two_factor_interactions"]


class AnalysisPlanRead(OffsetPage):
    """Current pin, outstanding declarations and a newest-first revision page."""

    current: AnalysisPlanRevisionRead | None
    current_convention_version: int
    missing_declarations: list[Literal["primary_question"]]
    effects_model_suggestion: EffectsModelSuggestion | None
    revisions: list[AnalysisPlanRevisionRead]

    paging_after = "revisions"
