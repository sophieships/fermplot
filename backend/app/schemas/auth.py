"""Pydantic schemas for authentication and principal identity."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.core.auth_config import AuthMode

if TYPE_CHECKING:
    from app.models.domain import ServicePrincipal, User

from app.schemas.common import ResponseModel


class WorkspaceAccess(BaseModel):
    """Validated active workspace membership exposed to the client."""

    id: UUID
    slug: str
    name: str
    role: str


class DelegatedGrant(BaseModel):
    """Live ceiling a presented delegated credential carries for exactly one request.

    Every field is re-read from the database on each request; nothing here is cached
    between requests and nothing here widens the bearer's live workspace membership.
    """

    model_config = ConfigDict(frozen=True)

    credential_id: UUID
    fingerprint: str
    workspace_id: UUID
    role_ceiling: str
    resource_mode: Literal["workspace", "runs"]
    scopes: frozenset[str]
    run_ids: frozenset[UUID]
    expires_at: datetime


class DemoAvailability(BaseModel):
    """Whether this deployment can start a demo session right now."""

    available: bool


class AuthModeResponse(BaseModel):
    """Authentication mode configured for this deployment."""

    mode: AuthMode


class Principal(ResponseModel):
    """Authenticated principal shared across human and service actors."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    display_name: str
    principal_type: Literal["user", "service"]
    roles: list[str]
    email: str | None = None
    platform_roles: list[str] = Field(default_factory=list)
    workspaces: list[WorkspaceAccess] = Field(default_factory=list)
    active_workspace: WorkspaceAccess | None = None
    example_workspace_id: UUID | None = None
    context_required: bool = False
    demo: bool = False
    registered: bool = Field(default=True, exclude=True)
    credential_type: Literal["session", "api_key", "delegated", "system"] | None = Field(
        default=None, exclude=True
    )
    delegated: DelegatedGrant | None = Field(default=None, exclude=True)
    session_id: UUID | None = Field(default=None, exclude=True)
    credential_expires_at: datetime | None = Field(default=None, exclude=True)
    api_key_hash: str | None = Field(default=None, exclude=True, repr=False)

    @classmethod
    def from_user(cls, user: User, roles: list[str]) -> "Principal":
        """Build a principal from a user record and resolved role names."""
        return cls(
            id=user.id,
            display_name=user.display_name,
            principal_type="user",
            roles=roles,
            email=user.email,
            platform_roles=roles,
        )

    @classmethod
    def from_service_principal(
        cls, service_principal: ServicePrincipal, roles: list[str]
    ) -> "Principal":
        """Build a principal from a service principal record and resolved role names."""
        return cls(
            id=service_principal.id,
            display_name=service_principal.name,
            principal_type="service",
            roles=roles,
            platform_roles=roles,
        )
