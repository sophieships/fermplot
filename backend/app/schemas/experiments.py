"""Validated study authoring, discovery and authored-history representations."""

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator
from pydantic.experimental.missing_sentinel import MISSING

from app.core.listing import OffsetPage
from app.core.experiment_status import ExperimentStatus
from app.schemas.common import CommandReceiptRead as CommonCommandReceiptRead, Revision

ExperimentTypeInput = Literal[
    "process_development", "optimization", "characterization", "comparison", "other"
]


def _trim(value: Any) -> Any:
    return value.strip() if isinstance(value, str) else value


def _nullable_trim(value: Any) -> Any:
    return (value.strip() or None) if isinstance(value, str) else value


Name = Annotated[str, Field(min_length=1, max_length=255), BeforeValidator(_trim)]
LongText = Annotated[str | None, Field(max_length=10000), BeforeValidator(_nullable_trim)]
Program = Annotated[str | None, Field(max_length=120), BeforeValidator(_nullable_trim)]


class ExperimentCreate(BaseModel):
    """Authored fields for a new planned experiment."""

    model_config = ConfigDict(extra="forbid")
    name: Name
    experiment_type: ExperimentTypeInput
    objective: LongText = None
    description: LongText = None
    program: Program = None
    owner_membership_id: UUID | None = None
    predecessor_id: UUID | None = None


class ExperimentPatch(BaseModel):
    """Explicit metadata edits; null clears only nullable fields."""

    model_config = ConfigDict(extra="forbid")
    name: Name | MISSING = MISSING
    experiment_type: ExperimentTypeInput | MISSING = MISSING
    objective: LongText = None
    description: LongText = None
    program: Program = None
    owner_membership_id: UUID | None = None
    predecessor_id: UUID | None = None

    @model_validator(mode="after")
    def validate_supplied_fields(self) -> "ExperimentPatch":
        """Reject empty edits and explicit null for required fields."""
        if not self.model_fields_set:
            raise ValueError("At least one field is required")
        return self


class ExperimentOwner(BaseModel):
    """Resolved human owner, including an inactive retained membership."""

    membership_id: UUID
    display_name: str
    is_active: bool


class ExperimentPredecessor(BaseModel):
    """Visible predecessor identity for navigation."""

    id: UUID
    name: str
    status: ExperimentStatus


class ExperimentRead(BaseModel):
    """Workspace experiment with bounded counts and authoring revisions."""

    id: UUID
    name: str
    description: str | None = None
    status: ExperimentStatus
    editable: bool
    run_count: int = Field(ge=0)
    created_at: datetime
    updated_at: datetime
    objective: str | None
    experiment_type: str
    program: str | None
    legacy_status: str | None
    owner_membership_id: UUID | None
    predecessor_id: UUID | None
    record_revision: Revision
    context_revision: Revision
    planned_unit_count: int = Field(ge=0)
    bound_unit_count: int = Field(ge=0)
    started_at: datetime | None = None
    completed_at: datetime | None = None
    archived_at: datetime | None = None
    archived_from_status: Literal["planned", "active", "completed"] | None = None


class ExperimentDetail(ExperimentRead):
    """Experiment with resolved owner and predecessor references."""

    owner: ExperimentOwner | None
    predecessor: ExperimentPredecessor | None


class ExperimentListResponse(OffsetPage):
    """Paginated list of workspace experiments."""

    paging_after = "experiments"
    experiments: list[ExperimentRead]


class ExperimentChangeCredential(BaseModel):
    """Same-workspace delegated credential the change's command acted through."""

    id: UUID
    name: str


class ExperimentChangeRead(BaseModel):
    """Immutable authored evidence for one experiment revision."""

    id: UUID
    sequence: Revision
    operation: str
    actor: str
    actor_principal_id: UUID | None
    reason: str | None
    request_id: str | None
    receipt_id: UUID | None
    delegated_credential: ExperimentChangeCredential | None
    record_revision: Revision
    context_revision: Revision
    changed_fields: list[str]
    before: dict[str, Any] | None
    after: dict[str, Any]
    digest: str
    created_at: datetime


class ExperimentActivityResponse(OffsetPage):
    """Bounded page of authored changes ordered newest first."""

    paging_after = "changes"
    changes: list[ExperimentChangeRead]


class CommandResultRead(BaseModel):
    """Stable reference to the result at the original commit."""

    kind: str
    id: UUID
    record_revision: Revision
    context_revision: Revision


class CommandReceiptRead(CommonCommandReceiptRead[CommandResultRead]):
    """Uniform success representation for first execution and retained replay."""


class ExperimentOwnerOption(BaseModel):
    """An active human membership available for optional study ownership."""

    membership_id: UUID
    display_name: str
    is_active: Literal[True] = True


class ExperimentOwnersResponse(OffsetPage):
    """Bounded workspace directory for owner selection."""

    paging_after = "owners"
    owners: list[ExperimentOwnerOption]


class ExperimentFacetsResponse(OffsetPage):
    """Bounded distinct program suggestions from workspace studies."""

    paging_after = "programs"
    programs: list[str]
