"""Pydantic schemas for audit log APIs."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import ResponseModel
from app.models.domain import AuditAction, TargetType


class AuditLogEntry(ResponseModel):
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


class AuditLogListResponse(BaseModel):
    """Paginated audit log response."""

    total: int = Field(..., ge=0)
    logs: list[AuditLogEntry]
    has_more: bool

