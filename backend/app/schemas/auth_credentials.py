"""Request schemas for the credential endpoints."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.emails import normalize_email
from app.core.passwords import MAX_PASSWORD_LENGTH


class LoginRequest(BaseModel):
    """Email and password submitted to the sign-in endpoint."""

    model_config = ConfigDict(extra="forbid")

    email: str = Field(..., min_length=3, max_length=255)
    # No minimum length here: a 422 would reveal the policy floor, which the hashing
    # boundary enforces. The maximum keeps an oversized body from reaching Argon2.
    password: str = Field(..., min_length=1, max_length=MAX_PASSWORD_LENGTH)

    @field_validator("email")
    @classmethod
    def normalize_address(cls, value: str) -> str:
        """Fold a submitted address to the form accounts are stored in."""
        return normalize_email(value)
