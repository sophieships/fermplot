"""Definitions and payloads for retaining a response's Effects outcome."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field

from app.core.artifact_vocabulary import TITLE_MAX, EffectsCaptureCause
from app.schemas.choice_coverage import NotAChoice, choice_bearing
from app.schemas.common import Closed, Digest, ResponseModel
from app.schemas.study_effects import ResponseEffects


@choice_bearing()
class EffectsSpec(Closed, ResponseModel):
    """One response's Effects outcome in its experiment."""

    kind: Annotated[Literal["effects:v1"], NotAChoice("Identifies the artifact format.")]
    schema_version: Annotated[Literal[1], NotAChoice("Identifies the schema version.")] = 1
    title: Annotated[str, NotAChoice("Names the artifact.")] = Field(
        min_length=1, max_length=TITLE_MAX
    )
    experiment_id: UUID
    response_id: UUID


class EffectsPreviewPayload(Closed):
    """One Effects outcome and the inputs that produced it."""

    kind: Literal["effects:v1"]
    schema_version: Literal[1] = 1
    response: ResponseEffects
    analysis_plan_revision: int
    convention_version: int
    model_version: int
    inputs_digest: Digest | None


class EffectsPayload(EffectsPreviewPayload):
    """One Effects outcome pinned to the capture that first retained it."""

    capture_id: UUID
    cause: EffectsCaptureCause
