"""Read-only comparisons against a retained result or an offline draft."""

from typing import Literal
from uuid import UUID

from pydantic import Field

from app.portable.fermplot.draft import DRAFT_BYTES, Paragraph, ReplicateDeclaration
from app.schemas.artifact_kpi import KpiPayload
from app.schemas.common import Closed, ResponseModel
from app.schemas.study_effects import ResponseEffects


class DraftReview(Closed):
    experiment_id: UUID
    draft_json: str = Field(min_length=1, max_length=DRAFT_BYTES)
    whole_current: bool = False


class SavedReview(Closed):
    materialization_id: UUID
    whole_current: bool = False


class ReviewNote(Closed):
    factor_version_ids: list[UUID]
    question: str
    intent: Literal["planned", "exploratory"]
    narrative: list[Paragraph]


class ReviewRun(Closed):
    run_id: UUID
    name: str
    replicate: str | None
    group: str | None
    draft_declaration: ReplicateDeclaration | None
    block: str | None
    role: str | None
    exclusion: str | None
    freshness: str
    reasons: list[str]
    original_analysis_run_id: UUID | None
    analysis_run_id: UUID | None
    analysis_result_id: UUID | None
    input_manifest_id: UUID | None
    changes: list[str]


class ResultReview(Closed, ResponseModel):
    experiment_id: UUID
    experiment_name: str
    response_id: UUID
    response_label: str
    note: ReviewNote | None
    changes: list[str]
    original: list[UUID]
    outside: dict[UUID, str]
    missing: list[UUID]
    whole_current: bool
    condition_kind: Literal["planned"]
    runs: list[ReviewRun]
    kpi: KpiPayload | None
    effects: ResponseEffects | None
    effects_factor_version_ids: dict[str, UUID]
