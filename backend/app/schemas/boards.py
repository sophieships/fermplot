"""Editable boards: their items, bindings, captions and narrative citation pins."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field, model_validator

from app.core.board_limits import BOARD_ITEM_LIMIT
from app.schemas.artifacts import (
    ArtifactAttribution,
    ArtifactFreshness,
    ArtifactKindName,
    TITLE_MAX,
)

from app.schemas.common import Closed, CommandReceiptRead, Digest, ResponseModel, Revision

BoardMode = Literal["grid", "document"]
BoardState = Literal["active", "archived"]
BoardItemBinding = Literal["current", "pinned"]
BoardItemOrigin = Literal["manual", "template", "detached"]
CitationState = Literal["current", "older"]
BOARD_PAGE_MAX = 100
CAPTION_MAX = 500
ITEM_KEY_PATTERN = r"^[a-z0-9][a-z0-9_-]{0,63}$"


class BoardItemLayout(Closed, ResponseModel):
    """Bounded placement of one item within its board's arrangement."""

    column_span: int = Field(default=12, ge=1, le=12)
    row_span: int = Field(default=1, ge=1, le=4)


class BoardCitationWrite(Closed):
    """One narrative citation: a same-board evidence key and the exact evidence pinned."""

    evidence_item_key: str = Field(
        pattern=ITEM_KEY_PATTERN,
        description="item_key of the item on this board that shows the cited artifact.",
    )
    materialization_id: UUID = Field(
        description="The materialization the narrative's citation node names."
    )


class BoardItemWrite(Closed):
    """One placed artifact; its position is its ordinal in the submitted item list."""

    item_key: str = Field(pattern=ITEM_KEY_PATTERN)
    artifact_id: UUID
    binding: BoardItemBinding = "current"
    pinned_materialization_id: UUID | None = None
    caption: str | None = Field(default=None, min_length=1, max_length=CAPTION_MAX)
    layout: BoardItemLayout = BoardItemLayout()
    detached: bool = False
    citations: list[BoardCitationWrite] = Field(
        default_factory=list,
        max_length=256,
        description="Only on a markdown:v1 item: one entry per materialization its narrative "
        "cites, no more and no fewer.",
    )

    @model_validator(mode="after")
    def _binding_names_its_evidence(self) -> "BoardItemWrite":
        """A pinned item names one materialization; a current item names none."""
        if (self.binding == "pinned") != (self.pinned_materialization_id is not None):
            raise ValueError("A pinned item names exactly one materialization")
        keys = [citation.evidence_item_key for citation in self.citations]
        if len(set(keys)) != len(keys):
            raise ValueError("Each cited evidence key appears once")
        return self


class BoardDocument(Closed):
    """The editable part of a board: its title, arrangement and ordered items."""

    title: str = Field(min_length=1, max_length=TITLE_MAX)
    mode: BoardMode
    items: list[BoardItemWrite] = Field(default_factory=list, max_length=BOARD_ITEM_LIMIT)

    @model_validator(mode="after")
    def _keys_are_unique(self) -> "BoardDocument":
        """Stable item keys identify positions across an edit, so they cannot repeat."""
        keys = [item.item_key for item in self.items]
        if len(set(keys)) != len(keys):
            raise ValueError("Each board item key appears once")
        return self


class BoardCreate(BoardDocument):
    """Create a draft board and place its first items."""


class BoardUpdate(BoardDocument):
    """Replace a board's title, arrangement and complete ordered item list."""


class BoardTemplateProvenance(Closed, ResponseModel):
    """The starter template an instantiation used, retained after an explicit detach."""

    key: str
    version: int = Field(ge=1)
    hash: Digest
    slot: str | None = None


class BoardCitationRead(Closed):
    """One citation and whether its pinned evidence is still what its item shows."""

    evidence_item_key: str
    artifact_id: UUID
    version_id: UUID
    materialization_id: UUID
    payload_hash: Digest
    state: CitationState


class BoardItemRead(Closed):
    """One placed artifact, the evidence it currently shows and its citation pins."""

    id: UUID
    item_key: str
    position: int = Field(ge=1, le=BOARD_ITEM_LIMIT)
    artifact_id: UUID
    kind: ArtifactKindName
    title: str
    binding: BoardItemBinding
    materialization_id: UUID
    pinned_version_id: UUID | None
    caption: str | None
    layout: BoardItemLayout
    origin: BoardItemOrigin
    template: BoardTemplateProvenance | None
    author: ArtifactAttribution
    authorship: Literal["human", "agent"]
    freshness: ArtifactFreshness
    citations: list[BoardCitationRead]
    created_at: datetime


class BoardRead(Closed):
    """One board identity, its arrangement and its template provenance."""

    id: UUID
    title: str
    mode: BoardMode
    state: BoardState
    record_revision: int = Field(ge=1)
    item_count: int = Field(ge=0, le=BOARD_ITEM_LIMIT)
    template: BoardTemplateProvenance | None
    template_bindings: dict | None
    creator: ArtifactAttribution
    authorship: Literal["human", "agent"]
    created_at: datetime
    archived_at: datetime | None


class BoardDetail(Closed, ResponseModel):
    """One board with every placed item, its evidence and its citation state."""

    schema_version: Literal[1] = 1
    board: BoardRead
    items: list[BoardItemRead]


class BoardPage(Closed, ResponseModel):
    """One page of boards with a stable scoped cursor."""

    schema_version: Literal[1] = 1
    items: list[BoardRead]
    next_cursor: str | None


class BoardResultRead(Closed):
    """Stable reference to the committed board at the original commit."""

    kind: Literal["board"]
    id: UUID
    record_revision: Revision


class BoardReceiptRead(CommandReceiptRead[BoardResultRead], Closed):
    """Reference-only receipt shared by first execution and retained replay."""
