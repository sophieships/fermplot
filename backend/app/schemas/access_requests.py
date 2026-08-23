"""Schemas for sign-up requests, their review, and invite acceptance."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.emails import normalize_email
from app.core.passwords import MAX_PASSWORD_LENGTH
from app.schemas.users import UserRead

AccessRequestStatus = Literal["pending", "approved", "declined"]


class AccessRequestSubmit(BaseModel):
    """What the public sign-up form sends."""

    model_config = ConfigDict(extra="forbid")

    email: str = Field(..., min_length=3, max_length=255)
    display_name: str = Field(..., min_length=1, max_length=255)
    organization: str | None = Field(default=None, max_length=255)
    reason: str | None = Field(default=None, max_length=2000)

    @field_validator("email")
    @classmethod
    def normalize_address(cls, value: str) -> str:
        """Fold the address to the form an account will be stored under."""
        return normalize_email(value)

    @field_validator("display_name", "organization", "reason")
    @classmethod
    def strip_text(cls, value: str | None) -> str | None:
        """Trim, and turn a whitespace-only optional field into an absent one."""
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None

    @field_validator("display_name")
    @classmethod
    def require_display_name(cls, value: str | None) -> str:
        """Refuse a name that was only whitespace."""
        if not value:
            raise ValueError("A display name is required")
        return value


class AccessRequestReceived(BaseModel):
    """The one answer the public form ever gets."""

    status: Literal["received"] = "received"


class AccessRequestRead(BaseModel):
    """One request as the review surface reports it.

    Attributes:
        id: The request's stable UUID.
        email: Normalized address the requester gave.
        display_name: Name the requester gave.
        organization: Optional lab or company name.
        reason: Optional free-text note.
        status: ``pending``, ``approved``, or ``declined``.
        created_at: When it was submitted.
        decided_at: When it was decided; null while pending.
        decided_by_user_id: Who decided; null while pending.
        user_id: The account approval created; null unless approved.
    """

    id: UUID
    email: str
    display_name: str
    organization: str | None
    reason: str | None
    status: AccessRequestStatus
    created_at: datetime
    decided_at: datetime | None
    decided_by_user_id: UUID | None
    user_id: UUID | None


class AccessRequestListResponse(BaseModel):
    """The review list returned by ``GET /api/access-requests``."""

    requests: list[AccessRequestRead]
    total: int


class AccessRequestApprove(BaseModel):
    """Options an administrator may set when approving."""

    model_config = ConfigDict(extra="forbid")

    platform_admin: bool = False
    grant_demo_workspace: bool = True
    workspace_name: str | None = Field(default=None, max_length=255)


class InviteIssued(BaseModel):
    """An invite link and its expiry, as every invite-issuing route returns them."""

    invite_url: str
    invite_expires_at: datetime


class AccessRequestApproved(InviteIssued):
    """What approval created, plus the invite to forward if mail does not arrive."""

    request: AccessRequestRead
    user: UserRead


class AccessRequestDecided(BaseModel):
    """The request after a decline."""

    request: AccessRequestRead


class InvitePreview(BaseModel):
    """Who an invite is for, shown before the password form."""

    email: str
    display_name: str


class AcceptInviteRequest(BaseModel):
    """An invite token and the password its holder chose."""

    model_config = ConfigDict(extra="forbid")

    token: str = Field(..., min_length=1, max_length=4096)
    # The policy floor is enforced at the hashing boundary so the message is
    # the same one every other password path gives.
    password: str = Field(..., min_length=1, max_length=MAX_PASSWORD_LENGTH)
