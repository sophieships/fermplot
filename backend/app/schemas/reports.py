"""The publish command and the Reports read API around the frozen publication manifest."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field, model_validator

from app.core.artifact_vocabulary import TITLE_MAX, DataStateReason
from app.models.domain import REPORT_ITEM_LIMIT
from app.schemas.artifacts import ArtifactAttribution
from app.schemas.common import Closed, CommandReceiptRead, Digest, ResponseModel, Revision
from app.schemas.report_publication import CAPTION_MAX, PublicationLayout

PUBLICATION_PAGE_MAX = 100
BOARD_ITEM_KEY_PATTERN = r"^[a-z0-9][a-z0-9_-]{0,63}$"
SourceState = Literal["current", "newer", "unavailable"]
PinState = Literal["current", "newer"]


class PublicationCitationPin(Closed):
    """One narrative citation the publisher reviewed: evidence key and exact materialization."""

    evidence_item_key: str = Field(pattern=BOARD_ITEM_KEY_PATTERN)
    materialization_id: UUID


class PublicationItemPin(Closed):
    """One item the publisher is pinning, with the exact chain it was reviewed under."""

    item_key: str = Field(pattern=BOARD_ITEM_KEY_PATTERN)
    artifact_id: UUID
    version_id: UUID
    materialization_id: UUID
    caption: str | None = Field(default=None, min_length=1, max_length=CAPTION_MAX)
    layout: PublicationLayout = PublicationLayout()
    citations: list[PublicationCitationPin] = Field(default_factory=list, max_length=256)

    @model_validator(mode="after")
    def _citations_name_other_items_once(self) -> "PublicationItemPin":
        """A narrative cites other items, each at most once."""
        keys = [citation.evidence_item_key for citation in self.citations]
        if len(set(keys)) != len(keys):
            raise ValueError("Each cited evidence key appears once")
        if self.item_key in keys:
            raise ValueError("An item cannot cite itself")
        return self


class PublicationAcknowledgements(Closed):
    """Explicit human review of what the edition will freeze; every field must be true."""

    narrative: Literal[True]
    sources_and_quality: Literal[True]
    warnings: Literal[True]
    pins: Literal[True]


class ReportPublishRequest(Closed):
    """Publish one document board as an immutable edition of exactly these pins."""

    title: str = Field(min_length=1, max_length=TITLE_MAX)
    mode: Literal["document"] = "document"
    items: list[PublicationItemPin] = Field(min_length=1, max_length=REPORT_ITEM_LIMIT)
    acknowledgements: PublicationAcknowledgements

    @model_validator(mode="after")
    def _keys_are_unique_and_citations_resolve(self) -> "ReportPublishRequest":
        """Item keys identify pins, and a citation names a key in this same request."""
        keys = [item.item_key for item in self.items]
        if len(set(keys)) != len(keys):
            raise ValueError("Each item key appears once")
        known = set(keys)
        for item in self.items:
            for citation in item.citations:
                if citation.evidence_item_key not in known:
                    raise ValueError("A citation names an item of this publication")
        return self


class PublicationSourceStatus(Closed, ResponseModel):
    """Whether current science has moved past the edition, from bounded counters only."""

    source_state: SourceState
    definition_state: PinState
    evidence_state: PinState
    reasons: list[DataStateReason] = Field(default_factory=list)


class ReportPublicationRead(Closed):
    """One immutable edition and, separately, how current sources compare to it."""

    id: UUID
    board_id: UUID
    board_revision: int = Field(ge=1)
    edition_number: int = Field(ge=1)
    title: str
    mode: Literal["document"]
    item_count: int = Field(ge=1, le=REPORT_ITEM_LIMIT)
    chart_panel_count: int = Field(ge=0)
    retained_point_count: int = Field(ge=0)
    catalogue_epoch: int = Field(ge=0)
    manifest_bytes: int = Field(ge=1)
    manifest_hash: Digest
    renderer_profile: str
    publisher: ArtifactAttribution
    published_at: datetime
    source_status: PublicationSourceStatus


class ReportPublicationDetail(Closed, ResponseModel):
    """One edition with its complete frozen manifest exactly as stored."""

    schema_version: Literal[1] = 1
    publication: ReportPublicationRead
    manifest: dict[str, object]


class ReportPublicationPage(Closed, ResponseModel):
    """One page of editions newest first with a stable scoped cursor."""

    schema_version: Literal[1] = 1
    items: list[ReportPublicationRead]
    next_cursor: str | None


class ReportPublicationResultRead(Closed):
    """Stable reference to the committed edition."""

    kind: Literal["report_publication"]
    id: UUID
    record_revision: Revision


class ReportPublicationReceiptRead(CommandReceiptRead[ReportPublicationResultRead], Closed):
    """Reference-only receipt shared by first execution and retained replay."""
