"""Pydantic schemas for authentication and principal identity."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

if TYPE_CHECKING:
    from app.models.domain import ServicePrincipal, User


class Principal(BaseModel):
    """Authenticated principal shared across human and service actors."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    display_name: str
    principal_type: Literal["user", "service"]
    roles: list[str]

    @classmethod
    def from_user(cls, user: User, roles: list[str]) -> "Principal":
        """Build a principal from a user record and resolved role names."""
        return cls(
            id=user.id,
            display_name=user.display_name,
            principal_type="user",
            roles=roles,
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
        )
