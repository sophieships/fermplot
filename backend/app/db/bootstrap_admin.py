"""Bootstrap a platform administrator or recover an institutional login.

An explicit operator command; ``docker-entrypoint.sh`` seeds personas only when
``ENV=development``.
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.emails import normalize_email
from app.core.passwords import PasswordPolicyError, hash_password
from app.db.seeds.starter import starter_storage
from app.models.domain import (
    AuditAction,
    OidcIdentity,
    Role,
    SessionRevocationReason,
    TargetType,
    User,
    UserRole,
    Workspace,
)
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from app.services.identity_audit import record_platform_role_granted, record_user_created
from app.services.users import (
    assign_recorded_membership,
    lock_identity_writes,
    lock_user,
    retire_links,
)

ADMIN_ROLE_NAME = "admin"
DEFAULT_DISPLAY_NAME = "Platform Administrator"
DEFAULT_WORKSPACE_SLUG = "default"
DEFAULT_WORKSPACE_NAME = "Default Workspace"
EMAIL_ENV = "BOOTSTRAP_ADMIN_EMAIL"
AUDIT = AuditContext(actor_name="bootstrap_admin", source="system")
PASSWORD_ENV = "BOOTSTRAP_ADMIN_PASSWORD"


class BootstrapAdminError(RuntimeError):
    """Raised when the first administrator cannot be created safely."""


@dataclass(frozen=True)
class BootstrapResult:
    """What one bootstrap run found and what it changed."""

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
        BootstrapAdminError: If the row is absent (the database was never migrated).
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
    """Create one workspace, one admin account, and the grants that link them, then commit.

    Idempotent: a re-run fills in only what is missing and never rewrites the
    password; ``password_provider`` is called only when the account is created.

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
    # Guard on "would this grant administrator access", not "would it create a
    # user": gating on creation let an address that collided with an ordinary
    # account silently promote that person to platform admin on a live database.
    if not force_add and platform_grant is None and db.query(User).first() is not None:
        detail = (
            "This database already has user accounts. Bootstrapping is for an empty deployment."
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
    initial = workspace is None and os.getenv("FERMPLOT_LAB_INSTALL") == "1"
    if workspace is None:
        workspace = Workspace(slug=workspace_slug, name=workspace_name, status="active")
        db.add(workspace)
        db.flush()
        changes.append(f"workspace {workspace_slug}")

    if platform_grant is None:
        db.add(UserRole(user_id=user.id, role_id=role.id))
        changes.append("platform admin role")
        if created_user:
            record_user_created(
                db,
                AUDIT,
                user,
                platform_roles=[ADMIN_ROLE_NAME],
                via="bootstrap_admin",
                strict=True,
            )
        else:
            record_platform_role_granted(db, AUDIT, user, role=ADMIN_ROLE_NAME, strict=True)

    if assign_recorded_membership(
        db, AUDIT, user, workspace_id=workspace.id, role_name=ADMIN_ROLE_NAME
    ):
        changes.append("workspace admin membership")

    with starter_storage(db, [workspace.id] if initial else []):
        db.commit()
    return BootstrapResult(
        user_id=user.id,
        workspace_id=workspace.id,
        email=normalized,
        workspace_slug=workspace_slug,
        created_user=created_user,
        changes=tuple(changes),
    )


def unlink_oidc(db: Session, user_id: UUID) -> None:
    """Remove one institutional credential and end its owner's sessions atomically."""
    # These services load the database configuration. Keep --help usable without it.
    from app.services.global_commands import run_global_command
    from app.services.sessions import revoke_all_sessions_for_user

    def unlink(_deadline: float) -> None:
        user = lock_user(db, user_id)
        identity = db.scalar(select(OidcIdentity).where(OidcIdentity.user_id == user_id))
        if user is None or identity is None:
            raise BootstrapAdminError("No institutional login for this user.")
        db.delete(identity)
        retire_links(db, user)
        revoke_all_sessions_for_user(db, user_id, reason=SessionRevocationReason.LOGOUT)
        log_event(
            db,
            ctx=AUDIT,
            action=AuditAction.UPDATE,
            target_type=TargetType.USER,
            target_id=str(user_id),
            after={"event": "oidc_unlinked"},
            strict=True,
        )

    run_global_command(
        db, "credential", handler=unlink, serializer=lambda: lock_identity_writes(db)
    )


def _prompt_email(explicit: str | None) -> str:
    """Resolve the administrator address from the flag, the environment, or a prompt."""
    if explicit not in (None, ""):
        return explicit
    from_environment = os.getenv(EMAIL_ENV)
    if from_environment not in (None, ""):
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
        BootstrapAdminError: If the two entries differ, or there is no terminal
            and no password in the environment.
    """
    from_environment = os.getenv(PASSWORD_ENV)
    if from_environment not in (None, ""):
        return from_environment
    if not sys.stdin.isatty():
        raise BootstrapAdminError(
            f"No administrator password. Set {PASSWORD_ENV}; there is no terminal to prompt on."
        )
    password = getpass.getpass("Administrator password: ")
    if password != getpass.getpass("Repeat password: "):
        raise BootstrapAdminError("The two passwords did not match")
    return password


def main() -> int:
    """Run one operator action without falling through to account creation."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--unlink-oidc",
        type=UUID,
        metavar="USER_ID",
        help="Remove an institutional login and end all browser sessions",
    )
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
    if args.unlink_oidc and (args.email or args.force_add):
        parser.error("--unlink-oidc cannot be combined with administrator creation")

    from app.db.database import SessionLocal

    db = SessionLocal()
    try:
        if args.unlink_oidc:
            unlink_oidc(db, args.unlink_oidc)
            print("Removed institutional login and ended browser sessions.")
            return 0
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
