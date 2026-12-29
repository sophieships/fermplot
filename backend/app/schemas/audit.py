"""Pydantic schemas for audit log APIs."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.audit_vocabulary import (
    CHANGE_REASON_NOTE_MAX_LENGTH,
    AuditAction,
    ChangeReason,
    TargetType,
)
from app.schemas.choice_coverage import NotAChoice
from app.schemas.common import ResponseModel


def _normalize_change_reason_note(value: object) -> object:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return value


def _validate_change_reason_pair(
    change_reason: ChangeReason | None,
    change_reason_note: str | None,
) -> None:
    if change_reason is None:
        if change_reason_note is not None:
            raise ValueError("change_reason_note cannot be set without change_reason")
        return
    if change_reason is ChangeReason.OTHER and change_reason_note is None:
        raise ValueError("change_reason_note is required when change_reason is 'other'")


class OptionalChangeReasonPayload(BaseModel):
    """Reusable mixin carrying an optional structured change reason and note."""

    change_reason: Annotated[
        ChangeReason | None, NotAChoice("Records the audit change reason for a mutation.")
    ] = Field(default=None, strict=False)
    change_reason_note: Annotated[
        str | None, NotAChoice("Records the optional audit change-reason note.")
    ] = Field(default=None, min_length=1, max_length=CHANGE_REASON_NOTE_MAX_LENGTH)

    @field_validator("change_reason_note", mode="before")
    @classmethod
    def _strip_change_reason_note(cls, value: object) -> object:
        return _normalize_change_reason_note(value)

    @model_validator(mode="after")
    def _check_change_reason(self) -> Self:
        _validate_change_reason_pair(self.change_reason, self.change_reason_note)
        return self


class ChangeReasonPayload(BaseModel):
    """Reusable mixin requiring a structured change reason and optional note."""

    change_reason: Annotated[
        ChangeReason, NotAChoice("Records the audit change reason for a mutation.")
    ] = Field(strict=False)
    change_reason_note: Annotated[
        str | None, NotAChoice("Records the optional audit change-reason note.")
    ] = Field(default=None, min_length=1, max_length=CHANGE_REASON_NOTE_MAX_LENGTH)

    @field_validator("change_reason_note", mode="before")
    @classmethod
    def _strip_change_reason_note(cls, value: object) -> object:
        return _normalize_change_reason_note(value)

    @model_validator(mode="after")
    def _check_change_reason(self) -> Self:
        _validate_change_reason_pair(self.change_reason, self.change_reason_note)
        return self


CHANGE_REASON_FIELDS = frozenset(ChangeReasonPayload.model_fields)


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
    change_reason: ChangeReason | None = None
    change_reason_note: str | None = Field(
        default=None, min_length=1, max_length=CHANGE_REASON_NOTE_MAX_LENGTH
    )


class AuditLogListResponse(BaseModel):
    """Paginated audit log response."""

    total: int = Field(..., ge=0)
    logs: list[AuditLogEntry]
    has_more: bool
