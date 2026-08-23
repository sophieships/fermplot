"""Request schemas for the credential endpoints."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.emails import normalize_email
from app.core.passwords import MAX_PASSWORD_LENGTH


class LoginRequest(BaseModel):
    """Email and password submitted to the sign-in endpoint."""

    model_config = ConfigDict(extra="forbid")

    email: str = Field(..., min_length=3, max_length=255)
    # The policy floor lives at the hashing boundary, not here: rejecting a
    # short password with 422 would tell an attacker the minimum length, and a
    # wrong password must look the same whatever its length. The maximum is
    # bounded so an oversized body never reaches Argon2.
    password: str = Field(..., min_length=1, max_length=MAX_PASSWORD_LENGTH)

    @field_validator("email")
    @classmethod
    def normalize_address(cls, value: str) -> str:
        """Fold a submitted address to the form accounts are stored in."""
        return normalize_email(value)
