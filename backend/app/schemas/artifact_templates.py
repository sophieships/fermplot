"""Immutable code-owned starter templates, their typed slots and their bindings."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.artifacts import ArtifactKindName, TITLE_MAX
from app.schemas.boards import BoardMode
from app.schemas.scientific_queries import SELECTION_MAX_RUNS, SERIES_RUN_LIMIT

TemplateSlotType = Literal[
    "run_ids", "acquisition_ids", "metric_id", "experiment_id", "response_id", "title", "text"
]
NARRATIVE_TEXT_MAX = 2000


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class TemplateSlotRead(_Closed):
    """One typed binding slot a starter template requires before it can be prepared."""

    name: str
    slot_type: TemplateSlotType
    required: bool
    minimum: int | None
    maximum: int | None


class TemplateItemRead(_Closed):
    """One artifact a starter template generates and the sibling items it cites."""

    item_key: str
    kind: ArtifactKindName
    position: int = Field(ge=1)
    title: str
    cites: list[str]


class TemplateRead(_Closed):
    """One immutable code-owned starter template and its complete binding contract."""

    key: str
    version: int = Field(ge=1)
    hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    title: str
    description: str
    mode: BoardMode
    slots: list[TemplateSlotRead]
    items: list[TemplateItemRead]


class TemplatesRead(_Closed):
    """Every starter template this build ships."""

    schema_version: Literal[1] = 1
    templates: list[TemplateRead]


class TemplateBindings(_Closed):
    """Complete typed bindings for one template; ids and bounded text, never a spec.

    Every slot a template can declare is a field here, so a binding carries no free-form
    JSON and a template that does not declare a slot refuses one that is supplied.
    """

    run_ids: list[UUID] | None = Field(default=None, min_length=1, max_length=SERIES_RUN_LIMIT)
    acquisition_ids: list[UUID] | None = Field(
        default=None, min_length=1, max_length=SELECTION_MAX_RUNS
    )
    metric_id: UUID | None = None
    experiment_id: UUID | None = None
    response_id: UUID | None = None
    title: str | None = Field(default=None, min_length=1, max_length=TITLE_MAX)
    narrative: str | None = Field(default=None, min_length=1, max_length=NARRATIVE_TEXT_MAX)


class TemplateRequest(_Closed):
    """Prepare or instantiate one starter template under complete bindings."""

    bindings: TemplateBindings


class TemplatePreviewItem(_Closed):
    """One prepared template item; a narrative reports the keys it will cite instead."""

    item_key: str
    kind: ArtifactKindName
    title: str
    payload: dict | None
    payload_bytes: int = Field(ge=1)
    definition_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    input_vector_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    warnings: list[dict]
    cites: list[str]


class TemplatePreviewRead(_Closed):
    """Ephemeral evidence for a complete binding; no artifact, board or domain row exists.

    A narrative item carries no payload or definition hash because its citations resolve
    to materializations that only exist once the template is instantiated.
    """

    schema_version: Literal[1] = 1
    key: str
    version: int = Field(ge=1)
    hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    mode: BoardMode
    items: list[TemplatePreviewItem]
    total_payload_bytes: int = Field(ge=1)
    total_retained_points: int = Field(ge=0)
    total_discovered_series: int = Field(ge=0)
    renderer_profile: str
    renderer_build: str
    captured_at: datetime

