"""Public profile library entries as the repository holds them and as the API lists them."""

from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from app.core.layout_profile.columns import METRIC_CODE_CHARS, UNIT_CHARS
from app.core.layout_profile.grammar import LayoutProfile
from app.core.listing import OffsetPage
from app.schemas.channel_rules import CHANNEL_RULES_MAX, ChannelName, IgnoreRule
from app.schemas.common import Closed, Digest
from app.schemas.experiments import Name
from app.schemas.source_profiles import StagedExample

LIBRARY_PAGE_MAX = 100
ENTRY_ID_PATTERN = r"^[a-z0-9]+(-[a-z0-9]+)*$"
ENTRY_ID_CHARS = 64

Text = Annotated[str, StringConstraints(min_length=1, max_length=255)]
Count = Annotated[int, Field(ge=0)]


class CatalogueRule(Closed):
    """The channel is the metric with this code, in the unit with this symbol or alias.

    A rule with no unit binds the metric only, and leaves the channel's unit to unit review.
    """

    action: Literal["metric"]
    metric: Annotated[str, StringConstraints(min_length=1, max_length=METRIC_CODE_CHARS)]
    unit: Annotated[str, StringConstraints(min_length=1, max_length=UNIT_CHARS)] | None = None


LibraryRule = Annotated[CatalogueRule | IgnoreRule, Field(discriminator="action")]


class LibraryProfile(Closed):
    """An entry's layout part and its channel rules by catalogue code."""

    layout: LayoutProfile
    channels: Annotated[dict[ChannelName, LibraryRule], Field(max_length=CHANNEL_RULES_MAX)]


class ExportAccounting(Closed):
    """How many rows the public export reads as under the entry's layout, by outcome."""

    rows_read: Count
    rows_excluded: Count
    rows_unread: Count
    blank_rows: Count


class LibraryOrigin(Closed):
    """The public export the entry was approved on, and the documentation that settled it."""

    file: Text
    url: Text
    sha256: Digest
    licence: Text
    attribution: Text
    documentation: Text
    accounting: ExportAccounting


class LibraryEntry(Closed):
    """One software version's layout: what it is, its default name, skeleton and origin."""

    software: Text
    version: Text
    name: Name
    skeleton: Text
    origin: LibraryOrigin


class LibraryEntryRead(Closed):
    """An entry as the library lists it."""

    id: str
    software: str
    version: str
    container: Literal["delimited", "workbook"]
    channel_count: int


class LibraryPage(OffsetPage):
    """The library's entries by id, with the window."""

    paging_after = "entries"
    entries: list[LibraryEntryRead]


class LibraryImport(StagedExample):
    """The staged file to propose the entry on, and a name in place of the entry's own."""

    name: Name | None = None
