"""Audit rows for identity events: who was let in, by whom, and what changed.

Each helper stages one global (``workspace_id`` null) ``audit_logs`` row through
``log_event`` in the caller's transaction, before the caller commits.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.domain import AccessRequest, AuditAction, TargetType, User
from app.services.audit import log_event
from app.services.audit_context import AuditContext


def user_snapshot(user: User) -> dict[str, Any]:
    """Describe an account for an audit payload, never including the hash itself."""
    return {
        "email": user.email,
        "display_name": user.display_name,
        "is_active": bool(user.is_active),
        "password_set": user.password_hash is not None,
    }


def record_user_created(
    db: Session,
    ctx: AuditContext,
    user: User,
    *,
    platform_roles: list[str],
    via: str,
    strict: bool | None = None,
) -> None:
    """Record a new account; ``via`` is ``"admin_create"`` or ``"access_request_approval"``."""
    log_event(
        db,
        ctx=ctx,
        action=AuditAction.CREATE,
        target_type=TargetType.USER,
        target_id=str(user.id),
        after={**user_snapshot(user), "platform_roles": platform_roles, "via": via},
        strict=strict,
    )


def record_user_updated(
    db: Session,
    ctx: AuditContext,
    user: User,
    *,
    before: dict[str, Any],
    strict: bool | None = None,
) -> None:
    """Record an administrative change to an account (rename, (de)activation, password)."""
    log_event(
        db,
        ctx=ctx,
        action=AuditAction.UPDATE,
        target_type=TargetType.USER,
        target_id=str(user.id),
        before=before,
        after=user_snapshot(user),
        strict=strict,
    )


def record_invite_issued(
    db: Session,
    ctx: AuditContext,
    user: User,
    *,
    expires_at: datetime,
    strict: bool | None = None,
) -> None:
    """Record that a set-password link was issued for an account."""
    log_event(
        db,
        ctx=ctx,
        action=AuditAction.UPDATE,
        target_type=TargetType.USER,
        target_id=str(user.id),
        after={"event": "invite_issued", "expires_at": expires_at.isoformat()},
        strict=strict,
    )


def record_invite_accepted(db: Session, ctx: AuditContext, user: User) -> None:
    """Record that the account's holder set a password through an invite link."""
    log_event(
        db,
        ctx=ctx,
        action=AuditAction.UPDATE,
        target_type=TargetType.USER,
        target_id=str(user.id),
        after={"event": "invite_accepted", **user_snapshot(user)},
        strict=True,
    )


def record_password_reset(db: Session, ctx: AuditContext, user: User) -> None:
    """Record that the account's holder replaced the password through a reset link."""
    log_event(
        db,
        ctx=ctx,
        action=AuditAction.UPDATE,
        target_type=TargetType.USER,
        target_id=str(user.id),
        after={"event": "password_reset", **user_snapshot(user)},
        strict=True,
    )


def record_password_rehashed(db: Session, ctx: AuditContext, user: User) -> None:
    """Record that sign-in stored the account's unchanged password under new hash parameters."""
    log_event(
        db,
        ctx=ctx,
        action=AuditAction.UPDATE,
        target_type=TargetType.USER,
        target_id=str(user.id),
        after={"event": "password_rehashed"},
        strict=True,
    )


def record_membership_changed(
    db: Session,
    ctx: AuditContext,
    user: User,
    *,
    event: str,
    workspace_id: UUID,
    role: str | None,
    strict: bool | None = None,
) -> None:
    """Record a membership_assigned or membership_revoked event; ``role`` is None when revoking."""
    log_event(
        db,
        ctx=ctx,
        action=AuditAction.UPDATE,
        target_type=TargetType.USER,
        target_id=str(user.id),
        after={"event": event, "workspace_id": str(workspace_id), "role": role},
        strict=strict,
    )


def record_platform_role_granted(
    db: Session,
    ctx: AuditContext,
    user: User,
    *,
    role: str,
    strict: bool | None = None,
) -> None:
    """Record a platform role granted to an account that already existed."""
    log_event(
        db,
        ctx=ctx,
        action=AuditAction.UPDATE,
        target_type=TargetType.USER,
        target_id=str(user.id),
        after={"event": "platform_role_granted", "role": role},
        strict=strict,
    )


def record_access_request_decided(
    db: Session,
    ctx: AuditContext,
    request: AccessRequest,
    *,
    details: dict[str, Any] | None = None,
    strict: bool | None = None,
) -> None:
    """Record an approval or a decline of a sign-up request; ``details`` is None for a decline."""
    log_event(
        db,
        ctx=ctx,
        action=AuditAction.REVIEW,
        target_type=TargetType.ACCESS_REQUEST,
        target_id=str(request.id),
        before={"status": "pending"},
        after={
            "status": request.status,
            "email": request.email,
            "display_name": request.display_name,
            **(details or {}),
        },
        strict=strict,
    )
