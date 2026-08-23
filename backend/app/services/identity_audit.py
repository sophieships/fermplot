"""Audit rows for identity events: who was let in, by whom, and what changed.

The data audit trail already records every measurement and curation write. Until
now nothing recorded the decisions that decide *who may make those writes* — an
approved access request, an issued invite, a password set through one, an
account deactivated. For a product whose pitch includes the audit chain, "who
let this user in" is exactly the event that belongs in it.

Every helper here stages one ``audit_logs`` row through ``log_event`` in the
caller's transaction, before the caller commits, so that under ``AUDIT_STRICT``
an unauditable identity change is rolled back together with its audit failure.
All rows are global (``workspace_id`` is null): accounts and sign-up requests are
not owned by a workspace, even when approval creates one.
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
) -> None:
    """Record a new account.

    Args:
        db: The caller's session; the row is staged, not committed.
        ctx: Actor and request metadata.
        user: The account just flushed.
        platform_roles: Platform roles granted at creation.
        via: ``"admin_create"`` or ``"access_request_approval"`` — the path
            that created it.
    """
    log_event(
        db,
        ctx=ctx,
        action=AuditAction.CREATE,
        target_type=TargetType.USER,
        target_id=str(user.id),
        after={**user_snapshot(user), "platform_roles": platform_roles, "via": via},
    )


def record_user_updated(
    db: Session,
    ctx: AuditContext,
    user: User,
    *,
    before: dict[str, Any],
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
    )


def record_invite_issued(
    db: Session,
    ctx: AuditContext,
    user: User,
    *,
    expires_at: datetime,
) -> None:
    """Record that a set-password link was issued for an account."""
    log_event(
        db,
        ctx=ctx,
        action=AuditAction.UPDATE,
        target_type=TargetType.USER,
        target_id=str(user.id),
        after={"event": "invite_issued", "expires_at": expires_at.isoformat()},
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
    )


def record_membership_changed(
    db: Session,
    ctx: AuditContext,
    user: User,
    *,
    event: str,
    workspace_id: UUID,
    role: str | None,
) -> None:
    """Record a workspace membership granted, re-roled, or revoked for an account.

    Args:
        db: The caller's session.
        ctx: Actor and request metadata.
        user: The account whose membership changed.
        event: ``"membership_assigned"`` or ``"membership_revoked"``.
        workspace_id: The workspace concerned.
        role: The role granted, or ``None`` for a revocation.
    """
    log_event(
        db,
        ctx=ctx,
        action=AuditAction.UPDATE,
        target_type=TargetType.USER,
        target_id=str(user.id),
        after={"event": event, "workspace_id": str(workspace_id), "role": role},
    )


def record_access_request_decided(
    db: Session,
    ctx: AuditContext,
    request: AccessRequest,
    *,
    details: dict[str, Any] | None = None,
) -> None:
    """Record an approval or a decline of a sign-up request.

    Args:
        db: The caller's session.
        ctx: Actor and request metadata — the deciding administrator.
        request: The request after ``_claim_pending`` set its status.
        details: What approval created (user, workspace, grants); ``None``
            for a decline.
    """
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
    )
