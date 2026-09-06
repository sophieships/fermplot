"""Validated study authoring, discovery and authored-history representations."""

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

ExperimentStatusFilter = Literal["planned", "active", "completed", "archived", "legacy"]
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
Revision = Annotated[str, Field(pattern=r"^(0|[1-9][0-9]*)$")]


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
    name: Name | None = None
    experiment_type: ExperimentTypeInput | None = None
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
        for field in ("name", "experiment_type"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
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
    status: str


class ExperimentRead(BaseModel):
    """Workspace experiment with bounded counts and authoring revisions."""

    id: UUID
    name: str
    description: str | None = None
    status: str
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
    archived_from_status: str | None = None


class ExperimentCapabilities(BaseModel):
    """Explicit availability of optional scientific response authoring and results."""

    responses: Literal[False] = False


class ExperimentDetail(ExperimentRead):
    """Experiment with resolved owner and predecessor references."""

    owner: ExperimentOwner | None
    predecessor: ExperimentPredecessor | None
    capabilities: ExperimentCapabilities = Field(default_factory=ExperimentCapabilities)


class ExperimentListResponse(BaseModel):
    """Paginated list of workspace experiments."""

    experiments: list[ExperimentRead]
    total: int
    limit: int
    offset: int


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
    record_revision: Revision
    context_revision: Revision
    changed_fields: list[str]
    before: dict[str, Any] | None
    after: dict[str, Any]
    digest: str
    created_at: datetime


class ExperimentActivityResponse(BaseModel):
    """Bounded page of authored changes ordered newest first."""

    changes: list[ExperimentChangeRead]
    total: int
    limit: int
    offset: int


class CommandResultRead(BaseModel):
    """Stable reference to the result at the original commit."""

    kind: str
    id: UUID
    record_revision: Revision
    context_revision: Revision


class CommandReceiptRead(BaseModel):
    """Uniform success representation for first execution and retained replay."""

    receipt_id: UUID
    operation: str
    idempotency_key: str
    status_code: int
    committed_at: datetime
    result: CommandResultRead


class ExperimentOwnerOption(BaseModel):
    """An active human membership available for optional study ownership."""

    membership_id: UUID
    display_name: str
    email: str
    is_active: Literal[True] = True


class ExperimentOwnersResponse(BaseModel):
    """Bounded workspace directory for owner selection."""

    owners: list[ExperimentOwnerOption]
    total: int
    limit: int
    offset: int


class ExperimentFacetsResponse(BaseModel):
    """Bounded distinct program suggestions from workspace studies."""

    programs: list[str]
    total: int
    limit: int
    offset: int
