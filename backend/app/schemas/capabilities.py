"""Live session discovery for workbench capabilities."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.schemas.common import Digest, ResponseModel

CapabilityName = Literal["planning", "responses", "artifacts", "reports", "agent_access"]
SwitchableCapability = Literal["artifacts", "reports", "agent_access"]


class CapabilityState(BaseModel):
    """Whether this build and server permit new work in a capability."""

    model_config = ConfigDict(extra="forbid", strict=True)
    enabled: bool
    operations: list[str]


class DelegatedAuthority(BaseModel):
    """Effective ceiling of the delegated credential this request presented."""

    model_config = ConfigDict(extra="forbid", strict=True)
    fingerprint: str
    resource_mode: Literal["workspace", "runs"]
    role_ceiling: str
    scopes: list[str]
    run_count: int
    expires_at: datetime
    operations: list[str]


class SessionCapabilities(ResponseModel):
    """Current workspace operations and implemented limits, never an authorization grant."""

    model_config = ConfigDict(extra="forbid", strict=True)
    schema_version: Literal[1] = 1
    schema_digest: Digest
    workspace_id: UUID | None
    context_required: bool
    capabilities: dict[CapabilityName, CapabilityState]
    limits: dict[str, int]
    delegated: DelegatedAuthority | None = None
