"""Database checks for the read-only demo account.

``POST /api/auth/demo`` hands a session for this account to anyone who asks, so every
check here fails closed: only viewer memberships in the example workspaces are served.
"""

from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from app.core.demo_access import (
    DEMO_ROLE,
    DEMO_USER_EMAIL_ENV,
    PUBLIC_EXAMPLE_SLUG,
    DemoAccountUnsafeError,
    DemoNotConfiguredError,
    demo_user_email,
    demo_workspace_slug,
)
from app.models.domain import Role, User, UserRole, Workspace, WorkspaceMembership

logger = logging.getLogger(__name__)


def demo_account_problem(db: Session, user: User | None) -> str | None:
    """Say why ``user`` must not be served as the demo account, or ``None`` if it may."""
    if user is None:
        return "no account holds the address"
    if not user.is_active:
        return "the account is deactivated"
    if user.password_hash is not None:
        return "the account has a password"
    if db.query(UserRole).filter(UserRole.user_id == user.id).first() is not None:
        return "the account holds a platform role"
    memberships = (
        db.query(Role.name, Workspace.status, Workspace.slug, Workspace.dataset_citation)
        .select_from(WorkspaceMembership)
        .join(Role, Role.id == WorkspaceMembership.role_id)
        .join(Workspace, Workspace.id == WorkspaceMembership.workspace_id)
        .filter(WorkspaceMembership.user_id == user.id, WorkspaceMembership.is_active.is_(True))
        .all()
    )
    if not memberships:
        return "the account has no active memberships"
    for role_name, workspace_status, _, _ in memberships:
        if role_name != DEMO_ROLE:
            return f"the account's membership role is {role_name!r}, not {DEMO_ROLE!r}"
        if workspace_status != "active":
            return f"the account's workspace is {workspace_status!r}"
    if len(memberships) > 1:
        allowed = {demo_workspace_slug(), PUBLIC_EXAMPLE_SLUG}
        slugs = {slug for _, _, slug, _ in memberships}
        if slugs != allowed or not any(
            slug == PUBLIC_EXAMPLE_SLUG and citation for _, _, slug, citation in memberships
        ):
            return "the account has memberships outside the demo and public example workspaces"
    return None


def resolve_demo_account(db: Session, *, lock: bool = False) -> User:
    """Return the configured account when its authority is limited to the examples.

    With ``lock``, the account row stays locked until the caller ends its transaction,
    the order credential writers use so a new session cannot escape a deactivation.

    Raises:
        DemoNotConfiguredError: If ``DEMO_USER_EMAIL`` is unset.
        DemoAccountUnsafeError: If the setting is unusable, or the account is missing,
            deactivated, has a password or a platform role, or holds unsafe memberships.
        SQLAlchemyError: Re-raised unchanged when the identity store cannot be read.
    """
    email = demo_user_email()
    if email is None:
        raise DemoNotConfiguredError(DEMO_USER_EMAIL_ENV)
    query = db.query(User).filter(User.email == email)
    if lock:
        query = query.populate_existing().with_for_update()
    user = query.first()
    reason = demo_account_problem(db, user)
    if reason is not None:
        logger.warning("Demo account is not served: %s", reason)
        raise DemoAccountUnsafeError(reason)
    assert user is not None
    return user
