"""Pydantic schemas for audit log APIs."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.domain import AuditAction, TargetType


class AuditLogEntry(BaseModel):
    """One audit log row returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    id: int = Field(ge=1)
    event_time: datetime
    actor: str = Field(min_length=1)
    action: AuditAction
    target_type: TargetType
    target_id: str | None = Field(default=None, min_length=1)
    before_json: dict[str, Any] | None = None
    after_json: dict[str, Any] | None = None
    request_id: str | None = None
    ip_address: str | None = None
    user_agent: str | None = None
    workspace_id: UUID | None = None
    hash_version: int = Field(default=2, ge=2, le=2)
    row_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    prev_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class AuditLogListResponse(BaseModel):
    """Paginated audit log response."""

    total: int = Field(..., ge=0)
    logs: list[AuditLogEntry]
    has_more: bool


class AuditLogVerifyResponse(BaseModel):
    """Audit hash-chain verification result."""

    valid: bool
    checked: int | None = Field(default=None, ge=0)
    first_id: int | None = Field(default=None, ge=1)
    last_id: int | None = Field(default=None, ge=1)
    broken_at_id: int | None = Field(default=None, ge=1)
    expected_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    actual_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _validate_consistency(self) -> "AuditLogVerifyResponse":
        if self.valid and self.broken_at_id is not None:
            raise ValueError("broken_at_id must be None when valid=True")
        if not self.valid and self.broken_at_id is None:
            raise ValueError("broken_at_id must be set when valid=False")
        return self
