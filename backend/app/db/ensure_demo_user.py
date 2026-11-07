"""Create the password-less demo account and make it a viewer of one workspace.

``POST /api/users`` always sets a password, so the account ``DEMO_USER_EMAIL`` names is
provisioned here, from inside the container. The run refuses, and writes nothing, when
the result would not pass the check ``POST /api/auth/demo`` makes before serving it.
``--deactivate`` closes the demo: it deactivates the account and revokes its sessions.
"""

from __future__ import annotations

import argparse
import os
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.demo_access import DEMO_ROLE, DEMO_USER_EMAIL_ENV, demo_account_problem
from app.core.emails import normalize_email
from app.db.ensure_demo_workspace import demo_workspace_slug
from app.models.domain import Role, User, Workspace, WorkspaceMembership
from app.services.audit_context import AuditContext
from app.services.delegated_credentials import USER_DEACTIVATED, revoke_ended_credentials
from app.services.sessions import REASON_DEACTIVATED, revoke_all_sessions_for_user
from app.services.users import lock_user

DEMO_DISPLAY_NAME = "Demo visitor"
DEACTIVATION_ACTOR = "ensure_demo_user --deactivate"


class DemoUserError(RuntimeError):
    """Raised when the demo account cannot be provisioned safely."""


@dataclass(frozen=True)
class DemoUserResult:
    """What one run found and what it changed."""

    user_id: UUID
    email: str
    workspace_id: UUID
    workspace_slug: str
    changes: tuple[str, ...]


def ensure_demo_user(
    db: Session,
    *,
    email: str,
    workspace_slug: str | None = None,
    display_name: str = DEMO_DISPLAY_NAME,
) -> DemoUserResult:
    """Create the demo account if needed, grant it ``viewer`` on one workspace, and commit.

    Idempotent. Never strips a password, a platform role or another membership from an
    existing account: it refuses instead, so an operator cannot demote a real account
    into a public one by naming it.

    Raises:
        DemoUserError: If the address is unusable, the workspace is missing or not
            active, or the account would not be served as the demo account.
    """
    workspace_slug = workspace_slug or demo_workspace_slug()
    try:
        normalized = normalize_email(email)
    except ValueError as exc:
        raise DemoUserError(str(exc)) from None

    workspace = db.query(Workspace).filter(Workspace.slug == workspace_slug).first()
    if workspace is None or workspace.status != "active":
        raise DemoUserError(f"No active workspace {workspace_slug!r}.")
    role = db.query(Role).filter(Role.name == DEMO_ROLE).first()
    if role is None:
        raise DemoUserError(f"No {DEMO_ROLE!r} role row; run the migrations first.")

    changes: list[str] = []
    user = db.query(User).filter(User.email == normalized).first()
    if user is None:
        user = User(email=normalized, display_name=display_name, password_hash=None, is_active=True)
        db.add(user)
        db.flush()
        changes.append(f"account {normalized}")

    membership = (
        db.query(WorkspaceMembership)
        .filter(
            WorkspaceMembership.workspace_id == workspace.id,
            WorkspaceMembership.user_id == user.id,
        )
        .first()
    )
    if membership is None:
        db.add(
            WorkspaceMembership(
                workspace_id=workspace.id, user_id=user.id, role_id=role.id, is_active=True
            )
        )
        changes.append("viewer membership")
    elif not membership.is_active or membership.role_id != role.id:
        membership.role_id = role.id
        membership.is_active = True
        changes.append("viewer membership")
    db.flush()

    problem = demo_account_problem(db, user)
    if problem is not None:
        db.rollback()
        raise DemoUserError(f"{normalized} cannot be the demo account: {problem}.")
    db.commit()
    return DemoUserResult(
        user_id=user.id,
        email=normalized,
        workspace_id=workspace.id,
        workspace_slug=workspace_slug,
        changes=tuple(changes),
    )


def deactivate_demo_user(db: Session, *, email: str) -> int:
    """Deactivate the demo account, revoke every session and credential it holds, and commit.

    Returns:
        How many live sessions were revoked.

    Raises:
        DemoUserError: If the address is unusable or no account holds it.
    """
    try:
        normalized = normalize_email(email)
    except ValueError as exc:
        raise DemoUserError(str(exc)) from None
    found = db.query(User.id).filter(User.email == normalized).scalar()
    user = lock_user(db, found) if found is not None else None
    if user is None:
        raise DemoUserError(f"No account holds {normalized}.")
    user.is_active = False
    revoked = revoke_all_sessions_for_user(db, user.id, reason=REASON_DEACTIVATED)
    revoke_ended_credentials(
        db,
        audit=AuditContext(actor_name=DEACTIVATION_ACTOR, source="system"),
        reason=USER_DEACTIVATED,
        user_id=user.id,
    )
    db.commit()
    return revoked


def main() -> int:
    """Ensure the demo account from the command line."""
    parser = argparse.ArgumentParser(
        description="Create the password-less demo account and make it a workspace viewer."
    )
    parser.add_argument("--email", help=f"Demo address; defaults to {DEMO_USER_EMAIL_ENV}")
    parser.add_argument("--workspace-slug", default=demo_workspace_slug())
    parser.add_argument(
        "--deactivate",
        action="store_true",
        help="Close the demo: deactivate the account and revoke its sessions.",
    )
    args = parser.parse_args()
    email = args.email or os.getenv(DEMO_USER_EMAIL_ENV)
    if not email:
        parser.error(f"Pass --email or set {DEMO_USER_EMAIL_ENV}.")

    from app.db.database import SessionLocal

    db = SessionLocal()
    try:
        if args.deactivate:
            revoked = deactivate_demo_user(db, email=email)
        else:
            result = ensure_demo_user(db, email=email, workspace_slug=args.workspace_slug)
    except DemoUserError as exc:
        parser.error(str(exc))
    finally:
        db.close()

    if args.deactivate:
        print(f"Deactivated {email}; revoked {revoked} live session(s).")
        return 0

    wrote = f"Wrote: {', '.join(result.changes)}. " if result.changes else "Nothing to do. "
    print(
        f"{wrote}{result.email} (user {result.user_id}) views workspace "
        f"{result.workspace_slug!r} ({result.workspace_id})."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
