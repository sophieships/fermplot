"""Explicit labeled reference authoring and bounded historical reference reads."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.core.listing import OffsetPage
from app.core.run_status import RunStatusValue
from app.schemas.common import JsonInteger


class ReferenceRunAdd(BaseModel):
    """Add a reference with an explicit label and display order."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    run_id: UUID
    label: str = Field(min_length=1, max_length=120)
    position: JsonInteger = Field(ge=1, le=2147483647, strict=True)


class ReferenceRunRead(BaseModel):
    """Retained reference interval with the target's current visible identity and state."""

    id: UUID
    run_id: UUID
    run_name: str
    run_status: RunStatusValue
    label: str
    position: int
    added_at: datetime
    added_change_id: UUID
    removed_at: datetime | None
    removed_change_id: UUID | None
    historical: bool


class ReferenceRunRemove(BaseModel):
    """Empty removal command that rejects unrecognized body fields."""

    model_config = ConfigDict(extra="forbid")


class ReferenceRunList(OffsetPage):
    """Bounded reference page with explicit historical status for archived targets."""

    paging_after = "references"
    references: list[ReferenceRunRead]
