"""Identity writes behind the platform-admin user management endpoints.

These helpers flush; the endpoints own the transaction and the HTTP error mapping.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.digests import short_fingerprint, signed_lock_key
from app.core.passwords import hash_password
from app.core.tokens import TokenClaims, TokenType
from app.db.results import affected_rows
from app.models.domain import (
    Role,
    User,
    UserRole,
    Workspace,
    WorkspaceMembership,
)
from app.services.audit_context import AuditContext
from app.services.identity_audit import record_membership_changed, user_snapshot

logger = logging.getLogger(__name__)


class UserServiceError(Exception):
    """Base class for identity writes that cannot be carried out."""


class DuplicateEmailError(UserServiceError):
    """Raised when an account already holds the requested email address."""


class UnknownRoleError(UserServiceError):
    """Raised when a role name has no row in the role vocabulary table."""


class UserNotFoundError(UserServiceError):
    """Raised when no account matches the requested ID."""


class LastPlatformAdminError(UserServiceError):
    """Raised when deactivation would remove the last administrator able to sign in."""


class WorkspaceNotFoundError(UserServiceError):
    """Raised when no workspace matches the requested ID."""


class MembershipNotFoundError(UserServiceError):
    """Raised when the account holds no membership in the requested workspace."""


@dataclass(frozen=True)
class MembershipProfile:
    """One workspace membership resolved to names the admin surface can show."""

    workspace: Workspace
    role_name: str
    is_active: bool


@dataclass(frozen=True)
class UserProfile:
    """An account with its platform roles and workspace memberships resolved."""

    user: User
    platform_roles: list[str]
    memberships: list[MembershipProfile]


@dataclass(frozen=True)
class UserUpdate:
    """An account after an admin change, with its snapshot from just after it was locked."""

    user: User
    before: dict[str, Any]


_IDENTITY_WRITES_LOCK = signed_lock_key(b"identity-admin-writes")


def lock_identity_writes(db: Session) -> None:
    """Serialize the platform-admin identity writes until the transaction ends."""
    db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _IDENTITY_WRITES_LOCK})


def _is_address_conflict(exc: IntegrityError) -> bool:
    """Return whether an integrity error is the address-uniqueness one; unidentifiable is not."""
    diagnostic = getattr(getattr(exc, "orig", None), "diag", None)
    return "email" in (getattr(diagnostic, "constraint_name", None) or "")


def _role_names_by_id(db: Session) -> dict[UUID, str]:
    """Return the whole role vocabulary keyed by ID."""
    return {role.id: role.name for role in db.query(Role).all()}


def _role_by_name(db: Session, name: str) -> Role:
    """Return one role row.

    Raises:
        UnknownRoleError: If the vocabulary holds no row with that name.
    """
    role = db.query(Role).filter(Role.name == name).first()
    if role is None:
        raise UnknownRoleError(f"No role named {name!r}")
    return role


def _profiles(db: Session, users: list[User]) -> list[UserProfile]:
    """Resolve platform roles and memberships for a set of accounts.

    Role and workspace IDs are indexed, not looked up with a default: the FKs
    make a miss corrupt data, and a dropped membership would read as "no access".
    """
    if not users:
        return []
    role_names = _role_names_by_id(db)
    workspaces = {workspace.id: workspace for workspace in db.query(Workspace).all()}
    wanted = {user.id for user in users}

    platform_roles: dict[UUID, list[str]] = {user.id: [] for user in users}
    for assignment in db.query(UserRole).all():
        if assignment.user_id in wanted:
            platform_roles[assignment.user_id].append(role_names[assignment.role_id])

    memberships: dict[UUID, list[MembershipProfile]] = {user.id: [] for user in users}
    for membership in db.query(WorkspaceMembership).all():
        if membership.user_id not in wanted:
            continue
        memberships[membership.user_id].append(
            MembershipProfile(
                workspace=workspaces[membership.workspace_id],
                role_name=role_names[membership.role_id],
                is_active=bool(membership.is_active),
            )
        )

    return [
        UserProfile(
            user=user,
            platform_roles=sorted(platform_roles[user.id]),
            memberships=sorted(memberships[user.id], key=lambda item: item.workspace.slug),
        )
        for user in users
    ]


def list_user_profiles(db: Session) -> list[UserProfile]:
    """Return every account with its roles and memberships, ordered by email."""
    return _profiles(db, db.query(User).order_by(User.email).all())


def load_user_profile(db: Session, user: User) -> UserProfile:
    """Return one account with its roles and memberships resolved."""
    return _profiles(db, [user])[0]


def lock_user(db: Session, user_id: UUID) -> User | None:
    """Freshly load and lock an account until the caller ends its transaction.

    Credential writers lock User before UserSession so a login cannot escape revocation.
    """
    return (
        db.query(User)
        .filter(User.id == user_id)
        .populate_existing()
        .with_for_update()
        .first()
    )


def share_lock_user(db: Session, user_id: UUID) -> User | None:
    """Freshly load an account and hold it against change until the transaction ends.

    Readers share the lock, so concurrent refreshes of one account do not queue.
    """
    return (
        db.query(User)
        .filter(User.id == user_id)
        .populate_existing()
        .with_for_update(read=True)
        .first()
    )


def lock_existing_user(db: Session, user_id: UUID) -> User:
    """Lock one account as ``lock_user`` does.

    Raises:
        UserNotFoundError: If no account has that ID.
    """
    user = lock_user(db, user_id)
    if user is None:
        raise UserNotFoundError(f"No user {user_id}")
    return user


def _raise_generations(db: Session, user: User, **generations) -> bool:
    raised = db.execute(
        update(User).where(User.id == user.id, User.is_active.is_(True)).values(**generations),
        execution_options={"synchronize_session": "fetch"},
    )
    return affected_rows(raised) == 1


def retire_links(db: Session, user: User) -> bool:
    """Raise an active account's link and reset generations, retiring every invite and reset.

    Returns whether the account was active; an inactive account's links were retired when
    it was deactivated.
    """
    return _raise_generations(
        db,
        user,
        link_generation=User.link_generation + 1,
        reset_generation=User.reset_generation + 1,
    )


def retire_resets(db: Session, user: User) -> bool:
    """Raise an active account's reset generation, retiring its reset links and no invite.

    Returns whether the account was active.
    """
    return _raise_generations(db, user, reset_generation=User.reset_generation + 1)


def link_is_current(user: User, claims: TokenClaims) -> bool:
    """Return whether an invite or reset link matches the account's credential and generation."""
    generation = (
        user.reset_generation
        if claims.token_type is TokenType.PASSWORD_RESET
        else user.link_generation
    )
    return (
        claims.password_fingerprint == short_fingerprint((user.password_hash or "").encode())
        and claims.link_generation == generation
    )


def _address_taken(db: Session, email: str) -> bool:
    """Return whether an account already holds this address."""
    return db.query(User).filter(User.email == email).first() is not None


def create_user(
    db: Session,
    *,
    email: str,
    display_name: str,
    password: str,
    platform_roles: list[str],
) -> User:
    """Create one account with a password and its platform role grants, and flush.

    Raises:
        DuplicateEmailError: If the address is already taken, including by a
            concurrent create caught at the unique constraint.
        UnknownRoleError: If a requested role has no vocabulary row.
        IntegrityError: Re-raised unchanged for any other constraint violation.
    """
    if _address_taken(db, email):
        raise DuplicateEmailError(email)

    roles = [_role_by_name(db, name) for name in platform_roles]
    user = User(
        email=email,
        display_name=display_name,
        password_hash=hash_password(password),
        is_active=True,
    )
    db.add(user)
    try:
        db.flush()
    except IntegrityError as exc:
        if not _is_address_conflict(exc):
            logger.exception("Unexpected integrity violation while creating an account")
            raise
        logger.info("Lost a concurrent create race for an account address")
        raise DuplicateEmailError(email) from exc

    for role in roles:
        db.add(UserRole(user_id=user.id, role_id=role.id))
    db.flush()
    return user


def update_user(
    db: Session,
    user_id: UUID,
    *,
    display_name: str | None = None,
    is_active: bool | None = None,
    password: str | None = None,
) -> UserUpdate:
    """Apply the non-``None`` account fields an admin may change, including a password set.

    Raises:
        UserNotFoundError: If no account has that ID.
        LastPlatformAdminError: If deactivation removes the last active admin with a password.
    """
    # Global-role lock precedes User, then UserSession: concurrent deactivations must
    # count administrators only after the preceding deactivation commits.
    if is_active is False:
        admin_role = (
            db.query(Role)
            .filter(Role.name == "admin")
            .populate_existing()
            .with_for_update()
            .one()
        )
    user = lock_existing_user(db, user_id)
    before = user_snapshot(user)
    if is_active is False and user.is_active and user.password_hash is not None:
        admin_ids = {
            assignment.user_id
            for assignment in db.query(UserRole).filter(UserRole.role_id == admin_role.id).all()
        }
        if user.id in admin_ids:
            other_admin = (
                db.query(User)
                .filter(
                    User.id.in_(admin_ids - {user.id}),
                    User.is_active.is_(True),
                    User.password_hash.is_not(None),
                )
                .populate_existing()
                .first()
            )
            if other_admin is None:
                raise LastPlatformAdminError(
                    "Keep another active platform administrator with a password "
                    "before deactivating this account."
                )
    if is_active is False:
        retire_links(db, user)
    if display_name is not None:
        user.display_name = display_name
    if is_active is not None:
        user.is_active = is_active
    if password is not None:
        user.password_hash = hash_password(password)
    db.flush()
    return UserUpdate(user=user, before=before)


def assign_membership(
    db: Session,
    user: User,
    *,
    workspace_id: UUID,
    role_name: str,
) -> bool:
    """Grant, re-role or reactivate one workspace membership; return whether anything changed.

    Raises:
        WorkspaceNotFoundError: If no active workspace has that ID.
        UnknownRoleError: If the role name has no vocabulary row.
    """
    workspace = db.get(Workspace, workspace_id)
    if workspace is None or workspace.status != "active":
        raise WorkspaceNotFoundError(f"No active workspace {workspace_id}")
    role = _role_by_name(db, role_name)

    membership = (
        db.query(WorkspaceMembership)
        .filter(
            WorkspaceMembership.workspace_id == workspace_id,
            WorkspaceMembership.user_id == user.id,
        )
        .first()
    )
    if membership is None:
        membership = WorkspaceMembership(
            workspace_id=workspace_id,
            user_id=user.id,
            role_id=role.id,
            is_active=True,
        )
        db.add(membership)
    elif membership.role_id == role.id and membership.is_active:
        return False
    else:
        membership.role_id = role.id
        membership.is_active = True
    db.flush()
    return True


def assign_recorded_membership(
    db: Session,
    ctx: AuditContext,
    user: User,
    *,
    workspace_id: UUID,
    role_name: str,
) -> bool:
    """Assign one membership and stage its strict audit row when anything changed.

    Raises:
        WorkspaceNotFoundError: If no active workspace has that ID.
        UnknownRoleError: If the role name has no vocabulary row.
    """
    if not assign_membership(db, user, workspace_id=workspace_id, role_name=role_name):
        return False
    record_membership_changed(
        db,
        ctx,
        user,
        event="membership_assigned",
        workspace_id=workspace_id,
        role=role_name,
        strict=True,
    )
    return True


def revoke_membership(
    db: Session,
    user: User,
    *,
    workspace_id: UUID,
) -> bool:
    """Deactivate one workspace membership, keeping the row; return whether it was active.

    Raises:
        MembershipNotFoundError: If the account holds no membership there.
    """
    membership = (
        db.query(WorkspaceMembership)
        .filter(
            WorkspaceMembership.workspace_id == workspace_id,
            WorkspaceMembership.user_id == user.id,
        )
        .first()
    )
    if membership is None:
        raise MembershipNotFoundError(f"No membership for user {user.id} in {workspace_id}")
    if not membership.is_active:
        return False
    membership.is_active = False
    db.flush()
    return True
