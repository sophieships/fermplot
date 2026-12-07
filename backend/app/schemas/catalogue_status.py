"""Pydantic schema for the active workspace's metric-catalogue state."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from app.models.responses import RecomputeState
from app.schemas.common import Digest, Revision
from app.schemas.scientific_specs import BalanceMethod

PilotPlanState = Literal["none", "current", "stale"]


class RecomputeGeneration(BaseModel):
    """The numerical releases, catalogue and active registration one sweep covers."""

    evaluator_version: int
    resolver_version: int
    balance_method_versions: dict[BalanceMethod, int] | None = None
    balance_resolver_version: int | None = None
    catalogue_epoch: Revision
    plan_registration_id: UUID | None
    plan_digest: Digest | None


class RecomputeStatus(BaseModel):
    """Global sweep state and the active workspace's counts at the last check."""

    status: RecomputeState
    generation: RecomputeGeneration | None
    pending_experiments: int
    pending_cells: int
    failed_cells: int
    blocked_reason: str | None


class CatalogueStatus(BaseModel):
    """Withheld observations in the workspace and whether the global pilot plan admits work.

    ``stale`` is true when curated observations in the workspace carry superseded unit
    evidence. ``pilot_plan`` is ``none`` with no active registration, ``stale`` when the
    active registration's approved catalogue rows have changed, it has no approved
    catalogue digest, or its plan schema is earlier than this release admits.
    Otherwise it is ``current``.
    """

    stale: bool
    pilot_plan: PilotPlanState
    recompute: RecomputeStatus
