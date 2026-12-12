"""Source profiles and their revisions as a workspace proposes, decides and reads them."""

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import ConfigDict, Field, field_validator

from app.core.listing import OffsetPage
from app.core.sample_order import SampleOrder
from app.core.timezone import validate_iana_timezone
from app.schemas.channel_rules import ChannelRules, StaleChannelRule
from app.schemas.choice_coverage import NotAChoice, choice_bearing
from app.schemas.common import Closed, CommandReceiptRead, Digest, ResponseModel, Revision
from app.schemas.experiments import Name
from app.schemas.source_files import TIMEZONE_CHARS

SOURCE_PROFILE_PAGE_MAX = 100


class StagedExample(Closed):
    """The staged example file a proposal is previewed on, and the zone it is read in."""

    source_file_id: Annotated[UUID, NotAChoice("Identifies the example file for review.")]
    timezone: Annotated[
        str | None, NotAChoice("Decodes the example file's timestamps for review.")
    ] = Field(default=None, min_length=1, max_length=TIMEZONE_CHARS)

    @field_validator("timezone")
    @classmethod
    def _zone(cls, value: str | None) -> str | None:
        if value is not None:
            validate_iana_timezone(value)
        return value


@choice_bearing()
class SourceProfileProposal(StagedExample):
    """A layout and channel rules to propose, the example file to preview them on, its zone."""

    layout: Annotated[dict[str, Any], NotAChoice("Decodes the layout of the source file.")]
    channels: ChannelRules = Field(default_factory=dict)
    sample_order: SampleOrder | None = None


@choice_bearing()
class SourceProfileCreate(SourceProfileProposal):
    """A new profile's name, and the layout its first revision proposes."""

    name: Annotated[Name, NotAChoice("Names the source profile.")]


class SourceProfileApproval(Closed):
    """The preview digest the approver saw, and the staged example file it was read from."""

    preview_digest: Digest
    source_file_id: UUID


class SourceProfileRevisionSummary(Closed):
    """A revision's number, state, digests and who proposed and decided it, when."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    revision_number: int
    state: Literal["proposed", "approved", "rejected"]
    body_digest: Digest
    example_sha256: Digest
    example_timezone: str | None
    preview_digest: Digest | None
    proposed_by: str
    proposed_at: datetime
    decided_by: str | None
    decided_at: datetime | None
    approved_preview_digest: Digest | None


class SourceProfileRevisionStatus(SourceProfileRevisionSummary):
    """A revision with its stale rules and the count of sources pinned to its rules."""

    stale_rules: list[StaleChannelRule]
    pinned_source_count: int


class SourceProfileRevisionRead(SourceProfileRevisionStatus):
    """One revision with the layout and the pinned channel rules its body holds."""

    profile_id: UUID
    example_source_file_id: UUID | None
    layout: dict[str, Any]
    channels: ChannelRules
    sample_order: Annotated[SampleOrder | None, NotAChoice("Echoes the reviewed sample order.")]


class SourceProfileSummary(Closed):
    """A profile and the latest of its approved revisions, which an upload names."""

    id: UUID
    name: str
    record_revision: int
    created_by: str
    created_at: datetime
    retired_at: datetime | None
    latest_approved_revision_id: UUID | None


class SourceProfileRevisionEntry(SourceProfileRevisionStatus):
    """A revision as a profile read lists it, with the data sources uploaded under it."""

    source_count: int


class SourceProfileRead(SourceProfileSummary):
    """A profile with every revision, newest first."""

    revisions: list[SourceProfileRevisionEntry]


class SourceProfilePage(Closed, ResponseModel):
    """One page of the workspace's source profiles with a stable scoped cursor."""

    schema_version: Literal[1] = 1
    items: list[SourceProfileSummary]
    next_cursor: str | None


class SourceProfilePinnedSource(Closed):
    """A source pinned to a revision's rules with its run and file names."""

    id: UUID
    run_id: UUID
    run_name: str
    filename: str | None


class SourceProfilePinnedSourcePage(OffsetPage):
    """A page of sources pinned to a revision's rules, oldest first."""

    paging_after = "data_sources"
    data_sources: list[SourceProfilePinnedSource]


class SourceProfileResultRead(Closed):
    """The profile or revision a command wrote, and the profile's record revision after it."""

    kind: Literal["source_profile", "source_profile_revision"]
    id: UUID
    record_revision: Revision


class SourceProfileReceiptRead(CommandReceiptRead[SourceProfileResultRead], Closed):
    """Reference-only receipt shared by first execution and retained replay."""
