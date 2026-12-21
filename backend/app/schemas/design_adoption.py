"""Commands and immutable history for reviewed run sheets."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import Field, StringConstraints

from app.core.listing import OffsetPage
from app.schemas.common import Closed, Digest, ResponseModel, Revision
from app.schemas.design_planner import PlannerProposal, PlannerRequest, PlannerSummary
from app.schemas.design_sizing import LossPolicy, SizingRequest, SizingSelection


class AdoptionCommand(Closed):
    digest: Digest
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class PlannerApply(AdoptionCommand):
    """Select one sheet from the comparison reviewed by this scientist."""

    request: PlannerRequest
    key: str = Field(min_length=1, max_length=50)


class SizingApply(AdoptionCommand):
    """Select the first qualifying sheet for the reviewed loss policy."""

    request: SizingRequest
    policy: LossPolicy


class PlannerSelection(PlannerSummary):
    request: PlannerRequest
    proposal: PlannerProposal


class AdoptionRecord(ResponseModel):
    record_revision: Revision
    created_at: datetime
    actor: str
    actor_principal_id: UUID
    reason: str
    preview_digest: Digest
    prior_revision_id: UUID
    revision_id: UUID
    prior_captures: dict[UUID, UUID]
    factor_labels: dict[UUID, str]
    response_labels: dict[UUID, str]
    response_unit_symbol: str | None
    added_unit_ids: list[UUID]


class PlannerRecord(AdoptionRecord, PlannerSelection):
    """A fixed-count comparison and the selected proposal."""


class SizingRecord(AdoptionRecord, SizingSelection):
    """A qualifying count and its original scenario scores."""


class PlannerHistory(OffsetPage):
    designs: list[PlannerRecord | SizingRecord]
