r"""Create the ``Demo Lab`` workspace and admit an operator account to it.

The database half of demo seeding, and the only half that has to run inside the
backend container: there is no workspace-create endpoint, so the row and the
membership are written directly, exactly as ``bootstrap_admin`` writes the
default workspace. The corpus itself is uploaded over HTTP by
``app.db.seed_demo_corpus``, which calls this module over ``ssh`` and never
touches the database.

Run it on its own only when the upload half is being re-run separately, from
the deploy directory on the host::

    docker compose --env-file .env.prod -f docker-compose.base.yml \\
        -f docker-compose.prod.yml exec -T backend \\
        python -m app.db.ensure_demo_workspace --email you@example.com
"""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.emails import normalize_email
from app.db.bootstrap_admin import ADMIN_ROLE_NAME, EMAIL_ENV
from app.models.domain import Role, User, Workspace, WorkspaceMembership

DEMO_WORKSPACE_SLUG = "demo-lab"
DEMO_WORKSPACE_NAME = "Demo Lab"
ACTIVE_STATUS = "active"


class DemoWorkspaceError(RuntimeError):
    """Raised when the demo workspace cannot be created or granted safely."""


@dataclass(frozen=True)
class DemoWorkspaceResult:
    """What one run found and what it changed.

    Attributes:
        workspace_id: The demo workspace, created or already present.
        workspace_slug: The workspace's stable slug.
        user_id: The account that now administers it.
        email: The normalized address that account is stored under.
        changes: Human-readable names of the rows this run wrote, empty when
            the run was a no-op.
    """

    workspace_id: UUID
    workspace_slug: str
    user_id: UUID
    email: str
    changes: tuple[str, ...]


def _account_email(raw: str) -> str:
    """Apply the shared address rule, as an operator-facing error.

    Raises:
        DemoWorkspaceError: If the value cannot be an account address.
    """
    try:
        return normalize_email(raw)
    except ValueError as exc:
        raise DemoWorkspaceError(str(exc)) from None


def _admin_role(db: Session) -> Role:
    """Return the ``admin`` role row installed by the schema baseline.

    Raises:
        DemoWorkspaceError: If the row is absent, which means the database was
            never migrated rather than that a role needs creating here.
    """
    role = db.query(Role).filter(Role.name == ADMIN_ROLE_NAME).first()
    if role is None:
        raise DemoWorkspaceError(
            f"No {ADMIN_ROLE_NAME!r} role row. The role vocabulary is installed by the "
            "schema baseline; run the migrations before seeding."
        )
    return role


def _operator_account(db: Session, email: str) -> User:
    """Return the account the demo workspace will be granted to.

    Raises:
        DemoWorkspaceError: If no such account exists, or it is deactivated.
            This command grants access; it never creates or revives an account,
            so a typo must fail loudly instead of seeding a workspace nobody
            can reach.
    """
    user = db.query(User).filter(User.email == email).first()
    if user is None:
        raise DemoWorkspaceError(
            f"No account for {email}. Run `python -m app.db.bootstrap_admin` first, "
            "and pass the address you bootstrapped."
        )
    if not user.is_active:
        raise DemoWorkspaceError(f"The account for {email} is deactivated.")
    return user


def ensure_demo_workspace(
    db: Session,
    *,
    email: str,
    workspace_slug: str = DEMO_WORKSPACE_SLUG,
    workspace_name: str = DEMO_WORKSPACE_NAME,
) -> DemoWorkspaceResult:
    """Create the demo workspace and make one existing account its administrator.

    Idempotent: a second run finds the workspace and the membership and writes
    nothing. It reactivates or re-grants a membership that was demoted, so a
    half-applied earlier run can be repaired by re-running.

    Args:
        db: An open session. This function commits it.
        email: Address of the account to admit; normalized before use.
        workspace_slug: Slug of the workspace to create or adopt.
        workspace_name: Name used only when the workspace is created.

    Returns:
        What was found and what was written.

    Raises:
        DemoWorkspaceError: If the address is unusable, the account is missing
            or deactivated, the role vocabulary is absent, or a workspace
            already holds the slug in a state the demo cannot be served from.
    """
    normalized = _account_email(email)
    role = _admin_role(db)
    user = _operator_account(db, normalized)
    changes: list[str] = []

    workspace = db.query(Workspace).filter(Workspace.slug == workspace_slug).first()
    if workspace is None:
        workspace = Workspace(slug=workspace_slug, name=workspace_name, status=ACTIVE_STATUS)
        db.add(workspace)
        db.flush()
        changes.append(f"workspace {workspace_slug}")
    elif workspace.status != ACTIVE_STATUS:
        # An archived or quarantined workspace is invisible to every read path,
        # so uploads would land somewhere the demo can never show. Reactivating
        # it here would silently undo whoever archived it.
        raise DemoWorkspaceError(
            f"Workspace {workspace_slug!r} exists with status {workspace.status!r}. "
            "Reactivate it deliberately, or seed under a different --workspace-slug."
        )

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
                workspace_id=workspace.id,
                user_id=user.id,
                role_id=role.id,
                is_active=True,
            )
        )
        changes.append("workspace admin membership")
    elif not membership.is_active or membership.role_id != role.id:
        membership.role_id = role.id
        membership.is_active = True
        changes.append("workspace admin membership")

    db.commit()
    return DemoWorkspaceResult(
        workspace_id=workspace.id,
        workspace_slug=workspace_slug,
        user_id=user.id,
        email=normalized,
        changes=tuple(changes),
    )


def _resolve_email(explicit: str | None) -> str:
    """Resolve the operator address from the flag, the environment, or a prompt.

    Raises:
        DemoWorkspaceError: If nothing supplies an address and there is no
            terminal to prompt on.
    """
    if explicit:
        return explicit
    from_environment = os.getenv(EMAIL_ENV)
    if from_environment:
        return from_environment
    if not sys.stdin.isatty():
        raise DemoWorkspaceError(
            f"No operator email. Pass --email or set {EMAIL_ENV}; there is no "
            "terminal to prompt on."
        )
    return input("Operator email: ")


def main() -> int:
    """Ensure the demo workspace from the command line."""
    parser = argparse.ArgumentParser(
        description="Create the demo workspace and grant an existing account admin on it."
    )
    parser.add_argument("--email", help=f"Operator address; also read from {EMAIL_ENV}")
    parser.add_argument("--workspace-slug", default=DEMO_WORKSPACE_SLUG)
    parser.add_argument("--workspace-name", default=DEMO_WORKSPACE_NAME)
    args = parser.parse_args()

    from app.db.database import SessionLocal

    db = SessionLocal()
    try:
        result = ensure_demo_workspace(
            db,
            email=_resolve_email(args.email),
            workspace_slug=args.workspace_slug,
            workspace_name=args.workspace_name,
        )
    except DemoWorkspaceError as exc:
        db.rollback()
        parser.error(str(exc))
    finally:
        db.close()

    if not result.changes:
        print(
            f"{result.email} already administers workspace {result.workspace_slug!r} "
            f"({result.workspace_id}); nothing to do."
        )
        return 0
    print(f"Wrote: {', '.join(result.changes)}.")
    print(
        f"{result.email} (user {result.user_id}) administers workspace "
        f"{result.workspace_slug!r} ({result.workspace_id})."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
