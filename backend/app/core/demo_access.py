"""The read-only demo account: which address it is, and whether it is safe to serve.

``POST /api/auth/demo`` hands a session for this account to anyone who asks, so every
check here fails closed: only viewer memberships in the example workspaces are served.
"""

from __future__ import annotations

import logging
import os
from datetime import timedelta

from sqlalchemy.orm import Session

from app.core.emails import normalize_email
from app.core.env import env_int
from app.models.domain import Role, User, UserRole, Workspace, WorkspaceMembership

logger = logging.getLogger(__name__)

DEMO_USER_EMAIL_ENV = "DEMO_USER_EMAIL"
DEMO_SESSION_HOURS_ENV = "DEMO_SESSION_HOURS"
DEFAULT_DEMO_SESSION_HOURS = 4
DEMO_ROLE = "viewer"
DEMO_WORKSPACE_SLUG = "demo-lab"
DEMO_WORKSPACE_SLUG_ENV = "DEMO_WORKSPACE_SLUG"
PUBLIC_EXAMPLE_SLUG = "public-example"


def demo_workspace_slug() -> str:
    """Return the shared example workspace's slug: ``DEMO_WORKSPACE_SLUG`` or ``demo-lab``."""
    return (os.getenv(DEMO_WORKSPACE_SLUG_ENV) or "").strip() or DEMO_WORKSPACE_SLUG


class DemoNotConfiguredError(Exception):
    """``DEMO_USER_EMAIL`` is unset: this deployment offers no demo."""


class DemoAccountUnsafeError(Exception):
    """The configured demo account is missing or has authority outside the examples."""


def demo_configured() -> bool:
    """Return whether this deployment names a demo account at all."""
    return bool(os.getenv(DEMO_USER_EMAIL_ENV, "").strip())


def demo_user_email() -> str | None:
    """Return the configured demo address in stored form, or ``None`` when unset.

    Raises:
        DemoAccountUnsafeError: If the setting is not an email address.
    """
    if not demo_configured():
        return None
    try:
        return normalize_email(os.getenv(DEMO_USER_EMAIL_ENV, ""))
    except ValueError as exc:
        raise DemoAccountUnsafeError(f"{DEMO_USER_EMAIL_ENV} is unusable: {exc}") from None


def is_demo_address(email: str | None) -> bool:
    """Return whether ``email`` is the configured demo account's address."""
    if email is None:
        return False
    try:
        configured = demo_user_email()
    except DemoAccountUnsafeError:
        return False
    return configured is not None and configured == email


def demo_session_lifetime() -> timedelta:
    """Return how long a demo session may be refreshed after it started.

    Raises:
        RuntimeError: If ``DEMO_SESSION_HOURS`` is not a positive whole number.
    """
    return timedelta(
        hours=env_int(
            DEMO_SESSION_HOURS_ENV,
            default=DEFAULT_DEMO_SESSION_HOURS,
            minimum=0,
            blank="strip",
            invalid="must be a positive whole number",
            below_minimum="must be a positive whole number",
        )
    )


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
