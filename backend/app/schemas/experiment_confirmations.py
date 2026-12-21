"""A reviewed setting, its immutable prediction and a single future observation."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field

from app.core.listing import OffsetPage
from app.core.study_limits import PLANNING_LIMITS
from app.schemas.common import Closed, Digest, FiniteFloat, JsonInteger, ResponseModel, Revision
from app.schemas.experiments import Program
from app.schemas.study_effects_prediction import EffectsPredictionRead


class CommitConfirmation(Closed):
    response_id: UUID
    setting: list[Annotated[str, Field(max_length=160)]] = Field(
        min_length=1, max_length=PLANNING_LIMITS["factors"]
    )
    block: str | None = Field(None, min_length=1, max_length=120)
    review_digest: Digest
    position: JsonInteger[Annotated[int, Field(ge=1, le=2147483647, strict=True)]]
    label: Program = None


class ConfirmationRead(ResponseModel):
    unit_id: UUID
    plan_revision_id: UUID
    created_at: datetime
    record_revision: Revision
    original: EffectsPredictionRead
    run_id: UUID | None
    status: Literal["awaiting_result", "compared", "unavailable"]
    reason: (
        Literal[
            "unit_retired",
            "binding_closed",
            "response_retired",
            "response_changed",
            "run_archived",
            "setting_changed",
            "result_not_current",
            "censored_result",
            "no_numeric_result",
            "non_positive_response",
        ]
        | None
    ) = None
    analysis_result_id: UUID | None = None
    observed: FiniteFloat | None = None
    inside: bool | None = None
    meets_original_limit: bool | None = None


class ConfirmationPage(OffsetPage):
    confirmations: list[ConfirmationRead]
