"""Request body of the clock alignment declaration and the run's data sources that carry it."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.core.listing import OffsetPage
from app.schemas.common import Closed
from app.schemas.source_files import ClockReviewRead, ImportOmission
from app.schemas.source_profile_matches import SourceProfileReference

ClockAlignmentKind = Literal["run_zero"]


class ClockAlignmentDeclare(Closed):
    """The statement declared about the zero of a data source's elapsed time."""

    kind: ClockAlignmentKind


class ClockAlignmentRead(BaseModel):
    """A source's declared alignment: the statement, who declared it and when."""

    kind: ClockAlignmentKind
    actor_name: str
    declared_at: datetime


class RunDataSourceRead(BaseModel):
    """One data source of a run and the clock alignment it carries, if any.

    Attributes:
        origin_provenance: ``relative_frame`` when the source's time is elapsed time only,
            the one case that can be aligned.
        source_profile: The profile and revision the source is read under, null for a
            source read under none.
        channel_rules_revision_id: The current rules pin, null for an unprofiled source.
        rules_stale: Whether any rule in that pin is stale.
    """

    id: UUID
    removed: bool = False
    replacing: bool = False
    replacement_error: str | None = None
    source_type: str
    source_kind: str
    source_name: str | None
    filename: str | None
    created_at: datetime
    origin_provenance: Literal["relative_frame"] | None
    clock_alignment: ClockAlignmentRead | None
    source_profile: SourceProfileReference | None
    channel_rules_revision_id: UUID | None
    rules_stale: bool
    clock_review: ClockReviewRead | None = Field(default=None, exclude_if=lambda v: v is None)
    omissions: list[ImportOmission] = Field(default_factory=list, exclude_if=lambda v: not v)


class RunDataSourceListResponse(OffsetPage):
    """A page of a run's data sources, oldest first."""

    paging_after = "data_sources"
    run_id: UUID
    data_sources: list[RunDataSourceRead]
