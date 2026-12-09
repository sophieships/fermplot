"""Provision the password-authenticated demo data author."""

from __future__ import annotations

import argparse
import json
import os
from collections.abc import Sequence
from pathlib import Path
from secrets import token_urlsafe

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.digests import ASCII_COMPACT, canonical_bytes
from app.core.emails import normalize_email
from app.core.passwords import verify_password
from app.db._files import write_private_text
from app.db.corpus.workspace import resolve_workspace
from app.models.domain import Role, User, UserRole, Workspace, WorkspaceMembership
from app.services.audit_context import AuditContext
from app.services.command_transactions import CommandBusyError, execute_bounded_command
from app.services.identity_audit import record_user_created
from app.services.users import (
    DuplicateEmailError,
    UnknownRoleError,
    assign_recorded_membership,
    create_user,
)

DEMO_AUTHOR_EMAIL_ENV = "DEMO_AUTHOR_EMAIL"
DEMO_AUTHOR_NAME = "fermPlot demo data"
DEMO_AUTHOR_ROLE = "scientist"


class DemoAuthorError(RuntimeError):
    """The demo author could not be provisioned or resolved."""


def _configured_email() -> str:
    try:
        return normalize_email(os.getenv(DEMO_AUTHOR_EMAIL_ENV, ""))
    except ValueError as exc:
        raise DemoAuthorError(f"Set {DEMO_AUTHOR_EMAIL_ENV} to a valid email address.") from exc


def _check_account(user: User) -> None:
    if (
        user.display_name != DEMO_AUTHOR_NAME
        or not user.is_active
        or user.password_hash in (None, "")
    ):
        raise DemoAuthorError(
            f"{DEMO_AUTHOR_EMAIL_ENV} must identify the active {DEMO_AUTHOR_NAME} account."
        )


def resolve_demo_author(db: Session, workspace: Workspace) -> User:
    """Resolve the configured author with an active scientist membership in the workspace."""
    user = db.scalar(
        select(User)
        .join(WorkspaceMembership, WorkspaceMembership.user_id == User.id)
        .join(Role, Role.id == WorkspaceMembership.role_id)
        .where(
            User.email == _configured_email(),
            WorkspaceMembership.workspace_id == workspace.id,
            WorkspaceMembership.is_active.is_(True),
            Role.name == DEMO_AUTHOR_ROLE,
        )
    )
    if user is None:
        raise DemoAuthorError(
            f"No active scientist membership for {DEMO_AUTHOR_EMAIL_ENV} in workspace "
            f"{workspace.slug!r}. Run `python -m app.db.ensure_demo_author "
            f"--workspace {workspace.slug} --credentials <path>`."
        )
    _check_account(user)
    return user


def _check_credentials(path: Path, user: User) -> None:
    if path.is_symlink() or not path.is_file() or path.stat().st_mode & 0o777 != 0o600:
        raise DemoAuthorError("Pass the existing demo author credentials file with mode 0600.")
    credentials = json.loads(path.read_text())
    password = credentials.get("password") if isinstance(credentials, dict) else None
    if (
        not isinstance(password, str)
        or credentials.get("email") != user.email
        or not verify_password(password, user.password_hash)
    ):
        raise DemoAuthorError("The credentials file does not match the demo author account.")


def _provision(db: Session, workspace_selector: str, path: Path) -> str | None:
    email = _configured_email()
    workspace = resolve_workspace(db, workspace_selector)
    db.refresh(workspace, with_for_update=True)
    if workspace.status != "active":
        raise DemoAuthorError(f"No active workspace {workspace_selector!r}.")

    user = db.scalar(select(User).where(User.email == email))
    password = None
    if user is None:
        if path.exists() or path.is_symlink():
            raise FileExistsError(f"Credentials file already exists: {path}")
        password = token_urlsafe(32)
        user = create_user(
            db, email=email, display_name=DEMO_AUTHOR_NAME, password=password, platform_roles=[]
        )
    else:
        _check_account(user)
        if db.scalar(select(UserRole.user_id).where(UserRole.user_id == user.id).limit(1)):
            raise DemoAuthorError("The demo author account holds a platform role.")
        _check_credentials(path, user)

    audit = AuditContext(actor_name="ensure_demo_author", source="system")
    if password is not None:
        record_user_created(
            db, audit, user, platform_roles=[], via="ensure_demo_author", strict=True
        )
    assign_recorded_membership(
        db, audit, user, workspace_id=workspace.id, role_name=DEMO_AUTHOR_ROLE
    )
    if password is None:
        return None
    payload = canonical_bytes({"email": email, "password": password}, ASCII_COMPACT)
    return payload.decode() + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    """Ensure the demo author and its private credentials from the command line."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", required=True, help="Demo workspace slug or UUID")
    parser.add_argument("--credentials", required=True, type=Path, help="Private JSON file")
    args = parser.parse_args(argv)

    from app.db.database import SessionLocal

    try:
        with SessionLocal() as db:
            credentials = execute_bounded_command(
                db, lambda _: _provision(db, args.workspace, args.credentials)
            )
        if credentials is not None:
            write_private_text(args.credentials, credentials)
    except (
        DemoAuthorError,
        CommandBusyError,
        DuplicateEmailError,
        UnknownRoleError,
        ValueError,
        OSError,
    ) as exc:
        parser.error(str(exc))
    print(f"Ready: {DEMO_AUTHOR_NAME} in workspace {args.workspace}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
