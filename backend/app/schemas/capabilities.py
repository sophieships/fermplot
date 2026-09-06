"""Live session discovery for independently gated workbench capabilities."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

CapabilityName = Literal[
    "planning", "responses", "artifacts", "reports", "agent_access", "screening"
]


class CapabilityState(BaseModel):
    """Whether this build and server permit new work in a capability."""

    model_config = ConfigDict(extra="forbid", strict=True)
    enabled: bool
    operations: list[str]


class SessionCapabilities(BaseModel):
    """Current workspace operations and implemented limits, never an authorization grant."""

    model_config = ConfigDict(extra="forbid", strict=True)
    schema_version: Literal[1] = 1
    schema_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    workspace_id: UUID | None
    context_required: bool
    capabilities: dict[CapabilityName, CapabilityState]
    limits: dict[str, int]
