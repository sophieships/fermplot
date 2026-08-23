"""Identity writes behind the platform-admin user management endpoints.

These helpers own the account, role, and membership rows; the endpoints own the
transaction boundary and the HTTP mapping of the errors raised here.

The directory reads are five flat table loads rather than joins. The identity
tables are small — a role vocabulary of four, one workspace row per tenant, one
account per person — and flat loads keep the shape a caller has to reason about
(and a test has to fake) down to ``SELECT * FROM one_table``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.passwords import hash_password
from app.models.domain import (
    Role,
    User,
    UserRole,
    Workspace,
    WorkspaceMembership,
)

logger = logging.getLogger(__name__)


class UserServiceError(Exception):
    """Base class for identity writes that cannot be carried out."""


class DuplicateEmailError(UserServiceError):
    """Raised when an account already holds the requested email address."""


class UnknownRoleError(UserServiceError):
    """Raised when a role name has no row in the role vocabulary table."""


class UserNotFoundError(UserServiceError):
    """Raised when no account matches the requested ID."""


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


def _is_address_conflict(exc: IntegrityError) -> bool:
    """Return whether an integrity error is the account-address uniqueness one.

    An error whose constraint cannot be identified counts as *not* the address
    conflict, so it is re-raised loudly rather than answered with a confident
    409 about the wrong thing.
    """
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

    Role and workspace IDs are indexed rather than looked up with a default.
    None of those columns can hold an ID its parent table lacks:
    ``workspace_memberships.role_id`` is ``ON DELETE RESTRICT``, while
    ``user_roles.role_id`` and ``workspace_memberships.workspace_id`` are
    ``ON DELETE CASCADE``, which take the row with the parent. So a miss means
    corrupt data. Reporting it — as a role named "unknown", or as a membership
    quietly dropped from the list — would be a lie no client could detect, and
    the omission is the more dangerous of the two: it reads as "this person has
    no access there".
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


def get_user(db: Session, user_id: UUID) -> User:
    """Load one account.

    Raises:
        UserNotFoundError: If no account has that ID.
    """
    user = db.get(User, user_id)
    if user is None:
        raise UserNotFoundError(f"No user {user_id}")
    return user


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
    """Create one account with a password and its platform role grants.

    Flushes but does not commit; the caller owns the transaction.

    Raises:
        DuplicateEmailError: If the address is already taken. Checked up front
            for a clean answer and again on the unique-constraint violation,
            which is the only thing that catches a concurrent create.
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
            # Relabelling every integrity violation as a duplicate address sends
            # an admin hunting for an account that does not exist, with nothing
            # in the log to escalate.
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
    user: User,
    *,
    display_name: str | None = None,
    is_active: bool | None = None,
    password: str | None = None,
) -> User:
    """Apply the account fields an admin may change, including a password set.

    Only fields passed as non-``None`` are touched. The request schema refuses an
    explicit null, so ``None`` here always means "absent", never "clear it".
    """
    if display_name is not None:
        user.display_name = display_name
    if is_active is not None:
        user.is_active = is_active
    if password is not None:
        user.password_hash = hash_password(password)
    db.flush()
    return user


def assign_membership(
    db: Session,
    user: User,
    *,
    workspace_id: UUID,
    role_name: str,
) -> WorkspaceMembership:
    """Grant, re-grant, or re-role one workspace membership.

    A revoked membership is reactivated rather than duplicated: the row is
    unique per workspace and user, and reusing it keeps the history intact.

    Raises:
        WorkspaceNotFoundError: If no workspace has that ID.
        UnknownRoleError: If the role name has no vocabulary row.
    """
    if db.get(Workspace, workspace_id) is None:
        raise WorkspaceNotFoundError(f"No workspace {workspace_id}")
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
    else:
        membership.role_id = role.id
        membership.is_active = True
    db.flush()
    return membership


def revoke_membership(
    db: Session,
    user: User,
    *,
    workspace_id: UUID,
) -> WorkspaceMembership:
    """Deactivate one workspace membership.

    Deactivation rather than deletion: principal resolution already filters on
    ``is_active``, the row is what any future audit of "who could see this
    workspace, when" reads, and deleting it would silently free the unique
    workspace/user slot.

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
    membership.is_active = False
    db.flush()
    return membership
