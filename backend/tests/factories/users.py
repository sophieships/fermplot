"""Committed accounts, memberships and sessions, and the rows a users write may change."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app.core.auth import ROTATION_GRACE
from app.core.passwords import hash_password
from app.core.tokens import issue_access_token, refresh_ttl, session_ttl
from app.db.bootstrap_admin import BootstrapResult, bootstrap_admin
from app.db.database import SessionLocal
from app.models.domain import AuditLog, Role, User, UserRole, UserSession, WorkspaceMembership
from tests.factories.access_requests import commit_workspace

USERS = "/api/users"
OPERATOR_EMAIL = "operator@example.com"
OPERATOR_PASSWORD = "first-administrator-password"
MEMBER_PASSWORD = "member-initial-password"


def user_path(user_id: UUID | str, suffix: str = "") -> str:
    """Return the path of one account, or of ``suffix`` under it."""
    return f"{USERS}/{user_id}{suffix}"


def new_account(**overrides) -> dict:
    """Return a create body for a new scientist account."""
    return {
        "email": "Member@Example.com",
        "display_name": "New Member",
        "password": MEMBER_PASSWORD,
        "platform_roles": ["scientist"],
        **overrides,
    }


def _role_id(db, name: str) -> UUID:
    return db.execute(select(Role.id).where(Role.name == name)).scalar_one()


def commit_user(
    email: str = "ada@example.com",
    *,
    password: str | None = None,
    is_active: bool = True,
    display_name: str = "Ada Lovelace",
    platform_roles: tuple[str, ...] = (),
) -> UUID:
    """Commit one account with optional password and platform roles; return its id."""
    with SessionLocal() as db:
        user = User(
            id=uuid4(),
            email=email,
            display_name=display_name,
            password_hash=hash_password(password) if password else None,
            is_active=is_active,
        )
        db.add(user)
        db.flush()
        db.add_all(UserRole(user_id=user.id, role_id=_role_id(db, name)) for name in platform_roles)
        db.commit()
        return user.id


def commit_membership(
    user_id: UUID, workspace_id: UUID, role: str, *, is_active: bool = True
) -> None:
    """Commit one workspace membership."""
    with SessionLocal() as db:
        db.add(
            WorkspaceMembership(
                id=uuid4(),
                workspace_id=workspace_id,
                user_id=user_id,
                role_id=_role_id(db, role),
                is_active=is_active,
            )
        )
        db.commit()


def commit_session(user_id: UUID, *, revoked_reason: str | None = None) -> UUID:
    """Commit one refresh-token family for ``user_id``, revoked when a reason is given."""
    with SessionLocal() as db:
        session = UserSession(
            id=uuid4(),
            user_id=user_id,
            current_token_id=uuid4().hex,
            revoked_at=datetime.now(timezone.utc) if revoked_reason else None,
            revoked_reason=revoked_reason,
        )
        db.add(session)
        db.commit()
        return session.id


def session_authorization(user_id: UUID, *, session_id: UUID | None = None) -> str:
    """Return the Authorization value for a live session."""
    token = issue_access_token(user_id, session_id=session_id or commit_session(user_id))
    return f"Bearer {token}"


def revoke_family(db, session_id: UUID) -> None:
    """Revoke one session family as a sign-out would, inside ``db``'s transaction."""
    family = db.get_one(UserSession, session_id)
    family.revoked_at = datetime.now(timezone.utc)
    family.revoked_reason = "logout"


def lapse_family(db, session_id: UUID) -> None:
    """Move one session family past its refresh window, inside ``db``'s transaction."""
    family = db.get_one(UserSession, session_id)
    family.created_at = family.last_rotated_at = (
        datetime.now(timezone.utc) - refresh_ttl() - ROTATION_GRACE - timedelta(minutes=1)
    )


def outlive_family(db, session_id: UUID, *, beyond: timedelta) -> None:
    """Start one family ``beyond`` past the session lifetime on the database clock.

    The family rotated a minute ago; a negative ``beyond`` leaves it inside the lifetime.
    """
    db.execute(
        text(
            "UPDATE user_sessions SET created_at = now() - :age,"
            " last_rotated_at = now() - interval '1 minute' WHERE id = :id"
        ),
        {"age": session_ttl() + beyond, "id": session_id},
    )


def session_reasons(user_id: UUID) -> dict[UUID, str | None]:
    """Return each of ``user_id``'s sessions with its revocation reason."""
    with SessionLocal() as db:
        rows = db.execute(
            select(UserSession.id, UserSession.revoked_reason).where(UserSession.user_id == user_id)
        )
        return dict(rows.all())


def memberships(user_id: UUID) -> dict[UUID, tuple[str, bool]]:
    """Return ``user_id``'s memberships as workspace id to (role, active)."""
    with SessionLocal() as db:
        rows = db.execute(
            select(WorkspaceMembership.workspace_id, Role.name, WorkspaceMembership.is_active)
            .join(Role, Role.id == WorkspaceMembership.role_id)
            .where(WorkspaceMembership.user_id == user_id)
        )
        return {workspace: (role, active) for workspace, role, active in rows}


def user_audit_rows() -> list[AuditLog]:
    """Return every audit row about an account, oldest first."""
    with SessionLocal() as db:
        return list(
            db.scalars(select(AuditLog).where(AuditLog.target_type == "user").order_by(AuditLog.id))
        )


@dataclass(frozen=True)
class IdentityState:
    """Every row a users write can add, change or revoke."""

    users: frozenset
    user_roles: frozenset
    memberships: frozenset
    sessions: frozenset
    audit_rows: int


def identity_state() -> IdentityState:
    """Read the identity tables in a fresh session."""
    with SessionLocal() as db:

        def rows(*columns) -> frozenset:
            return frozenset(db.execute(select(*columns)).all())

        return IdentityState(
            users=rows(User.id, User.email, User.display_name, User.is_active, User.password_hash),
            user_roles=rows(UserRole.user_id, UserRole.role_id),
            memberships=rows(
                WorkspaceMembership.user_id,
                WorkspaceMembership.workspace_id,
                WorkspaceMembership.role_id,
                WorkspaceMembership.is_active,
            ),
            sessions=rows(UserSession.id, UserSession.revoked_at, UserSession.revoked_reason),
            audit_rows=len(db.scalars(select(AuditLog.id)).all()),
        )


@pytest.fixture
def login_mode(monkeypatch):
    """Run JWT session sign-in over plain HTTP so the test client keeps its cookies."""
    monkeypatch.setenv("AUTH_MODE", "jwt")
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("JWT_SECRET", "users-integration-secret-of-enough-length")
    monkeypatch.setenv("EMAIL_BACKEND", "console")
    monkeypatch.setenv("PUBLIC_APP_URL", "https://beta.example")


@pytest.fixture
def operator(requires_postgres, login_mode) -> BootstrapResult:
    """Bootstrap the first platform administrator and its workspace."""
    with SessionLocal() as db:
        return bootstrap_admin(
            db, email=OPERATOR_EMAIL, password_provider=lambda: OPERATOR_PASSWORD
        )


@contextmanager
def signed_in(email: str, password: str) -> Iterator[TestClient]:
    """Yield a test client signed in through the session login."""
    from app.main import app

    with TestClient(app) as client:
        response = client.post("/api/auth/login", json={"email": email, "password": password})
        assert response.status_code == 200, response.text
        yield client


@pytest.fixture
def operator_client(operator):
    """Return a client signed in as the bootstrapped operator."""
    with signed_in(OPERATOR_EMAIL, OPERATOR_PASSWORD) as client:
        yield client


def set_password(user_id: UUID, password: str) -> None:
    """Commit a new password for ``user_id`` from outside any request."""
    with SessionLocal() as db:
        db.get_one(User, user_id).password_hash = hash_password(password)
        db.commit()


@dataclass(frozen=True)
class Targets:
    """An account with a password, a workspace it belongs to, one it does not, and an invitee."""

    user: UUID
    member_of: UUID
    open: UUID
    invitee: UUID


def commit_targets() -> Targets:
    """Commit the rows every users write can act on."""
    user = commit_user(password=MEMBER_PASSWORD)
    member_of = commit_workspace("lab", "Lab")
    commit_membership(user, member_of, "scientist")
    return Targets(
        user=user,
        member_of=member_of,
        open=commit_workspace("annex", "Annex"),
        invitee=commit_user("grace@example.com"),
    )


WRITES: dict[str, Callable[[TestClient, Targets], object]] = {
    "create": lambda client, _: client.post(USERS, json=new_account()),
    "update": lambda client, t: client.patch(user_path(t.user), json={"display_name": "Renamed"}),
    "invite": lambda client, t: client.post(user_path(t.invitee, "/invite")),
    "grant": lambda client, t: client.post(
        user_path(t.user, "/memberships"), json={"workspace_id": str(t.open), "role": "viewer"}
    ),
    "revoke": lambda client, t: client.delete(user_path(t.user, f"/memberships/{t.member_of}")),
}
EACH_WRITE = pytest.mark.parametrize("write", list(WRITES))


@dataclass(frozen=True)
class TwoAccounts:
    """Two accounts in two workspaces: with one row, a dropped ``user_id`` filter is invisible."""

    alice: UUID
    bob: UUID
    lab: UUID
    annex: UUID


@pytest.fixture
def two_accounts(requires_postgres) -> TwoAccounts:
    """Commit Alice and Bob, both members of the lab and neither of the annex."""
    alice = commit_user("alice@example.com", platform_roles=("scientist",))
    bob = commit_user("bob@example.com", platform_roles=("viewer",))
    lab, annex = commit_workspace("lab", "Lab"), commit_workspace("annex", "Annex")
    commit_membership(alice, lab, "technician")
    commit_membership(bob, lab, "viewer")
    return TwoAccounts(alice=alice, bob=bob, lab=lab, annex=annex)
