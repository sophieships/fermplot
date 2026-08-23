"""Create the first platform administrator on an empty production database.

An explicit operator command, deliberately not part of the container's automatic
start-up::

    docker compose -f docker-compose.prod.yml exec backend python -m app.db.bootstrap_admin

``docker-entrypoint.sh`` seeds personas only when ``ENV=development``; in
production it runs migrations and the readiness check and stops. Without this
command a fresh deployment ships a sign-in screen over an empty ``users`` table.
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.emails import normalize_email
from app.core.passwords import PasswordPolicyError, hash_password
from app.models.domain import (
    Role,
    User,
    UserRole,
    Workspace,
    WorkspaceMembership,
)

ADMIN_ROLE_NAME = "admin"
DEFAULT_DISPLAY_NAME = "Platform Administrator"
DEFAULT_WORKSPACE_SLUG = "default"
DEFAULT_WORKSPACE_NAME = "Default Workspace"
EMAIL_ENV = "BOOTSTRAP_ADMIN_EMAIL"
PASSWORD_ENV = "BOOTSTRAP_ADMIN_PASSWORD"


class BootstrapAdminError(RuntimeError):
    """Raised when the first administrator cannot be created safely."""


@dataclass(frozen=True)
class BootstrapResult:
    """What one bootstrap run found and what it changed.

    Attributes:
        user_id: The administrator account, created or already present.
        workspace_id: The workspace the administrator now administers.
        email: The normalized address the account is stored under.
        workspace_slug: The workspace's stable slug.
        created_user: Whether this run created the account. False means the
            account was already there and its password was left untouched.
        changes: Human-readable names of the rows this run wrote, empty when
            the run was a no-op.
    """

    user_id: UUID
    workspace_id: UUID
    email: str
    workspace_slug: str
    created_user: bool
    changes: tuple[str, ...]


def _account_email(raw: str) -> str:
    """Apply the shared address rule, as an operator-facing error.

    Raises:
        BootstrapAdminError: If the value cannot be an account address.
    """
    try:
        return normalize_email(raw)
    except ValueError as exc:
        raise BootstrapAdminError(str(exc)) from None


def _admin_role(db: Session) -> Role:
    """Return the platform ``admin`` role installed by the schema baseline.

    Raises:
        BootstrapAdminError: If the row is absent, which means the database was
            never migrated rather than that a role needs creating here.
    """
    role = db.query(Role).filter(Role.name == ADMIN_ROLE_NAME).first()
    if role is None:
        raise BootstrapAdminError(
            f"No {ADMIN_ROLE_NAME!r} role row. The role vocabulary is installed by the "
            "schema baseline; run the migrations before bootstrapping."
        )
    return role


def bootstrap_admin(
    db: Session,
    *,
    email: str,
    password_provider: Callable[[], str],
    display_name: str = DEFAULT_DISPLAY_NAME,
    workspace_slug: str = DEFAULT_WORKSPACE_SLUG,
    workspace_name: str = DEFAULT_WORKSPACE_NAME,
    force_add: bool = False,
) -> BootstrapResult:
    """Create one workspace, one admin account, and the grants that link them.

    Idempotent: a second run with the same email finds the account and only
    fills in whatever is missing. It never rewrites the password, so the command
    cannot quietly reset a live administrator's credentials, and
    ``password_provider`` is called only on the run that actually creates the
    account.

    Args:
        db: An open session. This function commits it.
        email: The administrator's address; normalized before use.
        password_provider: Called for the password only when creating.
        display_name: Name shown in the UI for the new account.
        workspace_slug: Slug of the workspace to create or adopt.
        workspace_name: Name used only when the workspace is created.
        force_add: Add an administrator even though other accounts exist.

    Returns:
        What was found and what was written.

    Raises:
        BootstrapAdminError: If the run would grant administrator access on a
            database that already holds accounts and ``force_add`` is not set,
            if the password is unusable, or if the role vocabulary is missing.
    """
    normalized = _account_email(email)
    changes: list[str] = []
    role = _admin_role(db)

    user = db.query(User).filter(User.email == normalized).first()
    platform_grant = (
        None
        if user is None
        else db.query(UserRole)
        .filter(UserRole.user_id == user.id, UserRole.role_id == role.id)
        .first()
    )
    # The guard is on "would this run grant administrator access", not on
    # "would it create a user". Gating on creation let a supplied address that
    # collided with an ordinary account silently promote that person to platform
    # admin on a live database — the exact outcome the refusal exists to prevent.
    # A re-run for an account that is already an administrator is the idempotent
    # case and passes through.
    if not force_add and platform_grant is None and db.query(User).first() is not None:
        detail = (
            "This database already has user accounts. Bootstrapping is for an "
            "empty deployment."
            if user is None
            else f"{normalized} already has an account and is not a platform "
            "administrator. Bootstrapping will not promote an existing account."
        )
        raise BootstrapAdminError(
            f"{detail} Pass --force-add to do it anyway. Existing passwords are "
            "never touched either way."
        )

    created_user = user is None
    if user is None:
        try:
            password_hash = hash_password(password_provider())
        except PasswordPolicyError as exc:
            raise BootstrapAdminError(str(exc)) from None
        user = User(
            email=normalized,
            display_name=display_name,
            password_hash=password_hash,
            is_active=True,
        )
        db.add(user)
        db.flush()
        changes.append(f"user {normalized}")

    workspace = db.query(Workspace).filter(Workspace.slug == workspace_slug).first()
    if workspace is None:
        workspace = Workspace(slug=workspace_slug, name=workspace_name, status="active")
        db.add(workspace)
        db.flush()
        changes.append(f"workspace {workspace_slug}")

    if platform_grant is None:
        db.add(UserRole(user_id=user.id, role_id=role.id))
        changes.append("platform admin role")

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
    return BootstrapResult(
        user_id=user.id,
        workspace_id=workspace.id,
        email=normalized,
        workspace_slug=workspace_slug,
        created_user=created_user,
        changes=tuple(changes),
    )


def _prompt_email(explicit: str | None) -> str:
    """Resolve the administrator address from the flag, the environment, or a prompt."""
    if explicit:
        return explicit
    from_environment = os.getenv(EMAIL_ENV)
    if from_environment:
        return from_environment
    if not sys.stdin.isatty():
        raise BootstrapAdminError(
            f"No administrator email. Pass --email or set {EMAIL_ENV}; there is no "
            "terminal to prompt on."
        )
    return input("Administrator email: ")


def _prompt_password() -> str:
    """Read the password from the environment, or prompt for it twice.

    Raises:
        BootstrapAdminError: If the two entries differ, or if there is no
            terminal to prompt on and the environment carries no password.
    """
    from_environment = os.getenv(PASSWORD_ENV)
    if from_environment:
        return from_environment
    if not sys.stdin.isatty():
        raise BootstrapAdminError(
            f"No administrator password. Set {PASSWORD_ENV}; there is no terminal "
            "to prompt on."
        )
    password = getpass.getpass("Administrator password: ")
    if password != getpass.getpass("Repeat password: "):
        raise BootstrapAdminError("The two passwords did not match")
    return password


def main() -> int:
    """Bootstrap the first administrator from the command line."""
    parser = argparse.ArgumentParser(description="Create the first platform administrator.")
    parser.add_argument("--email", help=f"Administrator address; also read from {EMAIL_ENV}")
    parser.add_argument("--display-name", default=DEFAULT_DISPLAY_NAME)
    parser.add_argument("--workspace-slug", default=DEFAULT_WORKSPACE_SLUG)
    parser.add_argument("--workspace-name", default=DEFAULT_WORKSPACE_NAME)
    parser.add_argument(
        "--force-add",
        action="store_true",
        help="Add an administrator even though the database already has accounts",
    )
    args = parser.parse_args()

    from app.db.database import SessionLocal

    db = SessionLocal()
    try:
        result = bootstrap_admin(
            db,
            email=_prompt_email(args.email),
            password_provider=_prompt_password,
            display_name=args.display_name,
            workspace_slug=args.workspace_slug,
            workspace_name=args.workspace_name,
            force_add=args.force_add,
        )
    except BootstrapAdminError as exc:
        db.rollback()
        parser.error(str(exc))
    finally:
        db.close()

    if not result.changes:
        print(
            f"Administrator {result.email} already administers workspace "
            f"{result.workspace_slug!r}; nothing to do."
        )
        return 0
    print(f"Wrote: {', '.join(result.changes)}.")
    print(
        f"Administrator {result.email} (user {result.user_id}) administers workspace "
        f"{result.workspace_slug!r} ({result.workspace_id})."
    )
    if not result.created_user:
        print("The account already existed; its password was left unchanged.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
