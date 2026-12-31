"""The reviewed layouts a staged file matches, and the profile revision a source was read under."""

from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import Field

from app.core.sample_order import SampleOrder
from app.schemas.channel_rules import ChannelRules
from app.schemas.choice_coverage import NotAChoice
from app.schemas.common import Closed


class SourceProfileRevisionRef(Closed):
    """A source profile revision by identity and number."""

    id: UUID
    revision_number: int


class SourceProfileReference(Closed):
    """A source profile by identity and name, and one of its revisions."""

    id: UUID
    name: str
    revision: SourceProfileRevisionRef


class SourceProfileRevisionDraft(Closed):
    """A body for ``POST /api/source-profiles/{id}/revisions``, as a partial match adapts it.

    ``layout`` is the reviewed layout set to the file's columns, ``channels`` the reviewed
    channel rules of the headers the file keeps, and ``timezone`` the zone the reviewed
    example was previewed in.
    """

    source_file_id: UUID
    timezone: str | None
    layout: dict[str, Any]
    channels: ChannelRules
    sample_order: Annotated[SampleOrder | None, NotAChoice("Copies the reviewed sample order.")]


class LibraryMatchRead(Closed):
    """A built-in reading, with a draft only when its columns and rules resolve."""

    id: str
    name: str
    exact: bool
    draft: SourceProfileRevisionDraft | None
    choose_series: bool
    changes: list[str]


class SourceProfileMatchRead(Closed):
    """A live profile whose latest approved revision can read or help review the file.

    An ``exact`` match reads the file as the revision read its example: an upload names
    the revision. A ``series_review`` match requires a new approval of the series columns on
    this file. A ``partial`` match decodes the file the same way, and its header row
    holds a time header and a value header of the revision with another set of columns.
    ``known`` lists the file's header cells the revision reads, ``new`` the others and
    ``absent`` the revision's header cells the file lacks. ``next_revision`` is the body
    that proposes the revision adapted to the file, absent for an exact match and when a
    new column's role is left to a question. ``sheet`` is the worksheet the revision's
    layout reads, absent for a delimited file.
    """

    kind: Literal["exact", "partial", "series_review"]
    profile: SourceProfileReference
    sheet: str | None
    known: list[str]
    new: list[str]
    absent: list[str]
    next_revision: SourceProfileRevisionDraft | None
    time_unit_changes: list[str] = Field(
        default_factory=list, exclude_if=lambda changes: not changes
    )
