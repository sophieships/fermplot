"""Schemas for the platform-admin user management surface."""

from __future__ import annotations

from typing import Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.authorization import WORKSPACE_ROLE_LEVEL
from app.core.passwords import MAX_PASSWORD_LENGTH, MIN_PASSWORD_LENGTH
from app.models.domain import ROLE_NAMES


def _normalized_email(value: str) -> str:
    """Fold an address to the single form accounts are stored and matched in."""
    return value.strip().lower()


class UserMembershipRead(BaseModel):
    """One workspace membership as the admin surface reports it."""

    workspace_id: UUID
    workspace_slug: str
    workspace_name: str
    role: str
    is_active: bool


class UserRead(BaseModel):
    """A user account as the platform-admin surface exposes it.

    Every field is listed explicitly instead of reading the ORM model through
    ``from_attributes``: that would put ``password_hash`` one forgotten
    exclusion away from every response.

    Attributes:
        id: The account's stable UUID.
        email: Lower-cased address used for sign-in.
        display_name: Name shown in the UI and in audit views.
        is_active: Whether the account can authenticate.
        platform_roles: Global role names granted to the account.
        memberships: Workspace memberships, active and revoked alike.
    """

    id: UUID
    email: str
    display_name: str
    is_active: bool
    platform_roles: list[str]
    memberships: list[UserMembershipRead]


class UserListResponse(BaseModel):
    """The user directory returned by ``GET /api/users``."""

    users: list[UserRead]
    total: int


class UserCreateRequest(BaseModel):
    """A new account, with the password an admin sets for it."""

    # Unknown keys are refused rather than dropped. This surface grants
    # privileges, and silently ignoring a field an admin sent is the failure
    # mode that ends with someone believing a role was assigned.
    model_config = ConfigDict(extra="forbid")

    email: str = Field(..., min_length=3, max_length=255)
    display_name: str = Field(..., min_length=1, max_length=255)
    password: str = Field(..., min_length=MIN_PASSWORD_LENGTH, max_length=MAX_PASSWORD_LENGTH)
    platform_roles: list[str] = Field(default_factory=list)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        """Store the address in the form sign-in will look it up by."""
        return _normalized_email(value)

    @field_validator("platform_roles")
    @classmethod
    def validate_platform_roles(cls, value: list[str]) -> list[str]:
        """Reject role names outside the fixed vocabulary."""
        unknown = sorted(set(value) - ROLE_NAMES)
        if unknown:
            raise ValueError(f"Unknown platform role(s): {', '.join(unknown)}")
        return sorted(set(value))


class UserUpdateRequest(BaseModel):
    """Editable account fields, including an administrative password set.

    ``platform_roles`` is deliberately not here — role changes are not
    implemented — so sending it is a 422 rather than a silently ignored key.
    """

    model_config = ConfigDict(extra="forbid")

    display_name: str | None = Field(default=None, min_length=1, max_length=255)
    is_active: bool | None = None
    password: str | None = Field(
        default=None,
        min_length=MIN_PASSWORD_LENGTH,
        max_length=MAX_PASSWORD_LENGTH,
    )

    @model_validator(mode="after")
    def reject_empty_update(self) -> Self:
        """Refuse a request that would change nothing.

        An explicit ``null`` is refused as well as an absent field. No field
        here is semantically nullable — there is no "clear the display name"
        operation — so ``None`` reaching the writer can only mean "untouched",
        and accepting ``{"password": null}`` would answer 200 to a password
        that was never set.
        """
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided")
        nulled = sorted(name for name in self.model_fields_set if getattr(self, name) is None)
        if nulled:
            raise ValueError(f"Field(s) may not be null: {', '.join(nulled)}")
        return self


class MembershipAssignRequest(BaseModel):
    """A workspace membership to grant or re-grant."""

    model_config = ConfigDict(extra="forbid")

    workspace_id: UUID
    role: str

    @field_validator("role")
    @classmethod
    def validate_role(cls, value: str) -> str:
        """Reject anything outside the workspace role ladder."""
        if value not in WORKSPACE_ROLE_LEVEL:
            allowed = ", ".join(sorted(WORKSPACE_ROLE_LEVEL))
            raise ValueError(f"role must be one of: {allowed}")
        return value
