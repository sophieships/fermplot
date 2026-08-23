"""Schemas for self-service password reset: the request for a link, and its use."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.emails import normalize_email
from app.core.passwords import MAX_PASSWORD_LENGTH


class ForgotPasswordRequest(BaseModel):
    """The address a person asks a reset link for."""

    model_config = ConfigDict(extra="forbid")

    email: str = Field(..., min_length=3, max_length=255)

    @field_validator("email")
    @classmethod
    def normalize_address(cls, value: str) -> str:
        """Fold a submitted address to the form accounts are stored in."""
        return normalize_email(value)


class ForgotPasswordReceived(BaseModel):
    """The one answer the forgot-password form gives, whatever the address was."""

    status: Literal["received"] = "received"


class PasswordResetPreview(BaseModel):
    """Who a reset link is for, shown before the password form."""

    email: str
    display_name: str


class PasswordResetRequest(BaseModel):
    """A reset token and the replacement password its holder chose."""

    model_config = ConfigDict(extra="forbid")

    token: str = Field(..., min_length=1, max_length=4096)
    # The policy floor is enforced at the hashing boundary so the message is
    # the same one every other password path gives.
    password: str = Field(..., min_length=1, max_length=MAX_PASSWORD_LENGTH)
