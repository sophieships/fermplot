"""Pydantic schema for the active workspace's metric-catalogue state."""

from typing import Literal

from pydantic import BaseModel

PilotPlanState = Literal["none", "current", "stale"]


class CatalogueStatus(BaseModel):
    """Withheld observations in the workspace and whether the global pilot plan admits work.

    ``stale`` is true when curated observations in the workspace carry superseded unit
    evidence. ``pilot_plan`` is ``none`` with no active registration, ``stale`` when the
    active registration's epoch is not the current catalogue epoch or its plan schema is
    earlier than this release admits, and ``current`` otherwise.
    """

    stale: bool
    pilot_plan: PilotPlanState
