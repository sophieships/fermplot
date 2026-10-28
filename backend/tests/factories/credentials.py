"""Accounts, tokens, held locks and observed rows for the public credential routes."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from threading import Event, Thread
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from passlib.hash import argon2
from sqlalchemy import event, select, text

from app.api.session_cookies import JWT_REFRESH_COOKIE
from app.core.auth import JWT_ACCESS_COOKIE
from app.db.database import SessionLocal, engine
from app.models.domain import AccessRequest, AuditLog, User, UserSession
from app.services.access_requests import issue_invite
from app.services.password_reset import issue_password_reset
from app.db.ensure_demo_user import ensure_demo_user
from tests.factories.access_requests import commit_workspace
from tests.factories.users import IdentityState, commit_user, identity_state
from tests.platform_route_support import wait_for_a_lock_waiter

DEMO_EMAIL = "demo@fermplot.test"
PASSWORD = "credential-suite-password"
REPLACEMENT = "credential-suite-replacement"
LOGIN = "/api/auth/login"
REFRESH = "/api/auth/refresh"
LOGOUT = "/api/auth/logout"
DEMO = "/api/auth/demo"
REQUEST_ACCESS = "/api/auth/request-access"
INVALID_CREDENTIALS = (401, "invalid_credentials")
INVALID_REFRESH = (401, "invalid_refresh_token")
AUTH_BUSY = (503, "auth_service_busy")


@dataclass(frozen=True)
class Recovery:
    """One credential-replacement route, its refusal code and its audit event."""

    path: str
    refusal: str
    event: str
    issue: Callable


RECOVERY = {
    "invite": Recovery("/api/auth/accept-invite", "invalid_invite", "invite_accepted", issue_invite),
    "password_reset": Recovery(
        "/api/auth/password-reset", "invalid_password_reset", "password_reset", issue_password_reset
    ),
}
EACH_RECOVERY = pytest.mark.parametrize("kind", list(RECOVERY))


@pytest.fixture
def credential_client(requires_postgres, login_mode):
    """Return a client for the public credential routes over plain HTTP."""
    from app.main import app

    with TestClient(app) as client:
        yield client


@pytest.fixture
def demo_account(requires_postgres, login_mode, monkeypatch) -> UUID:
    """Commit the password-less demo viewer of an active demo workspace; return its id."""
    monkeypatch.setenv("DEMO_USER_EMAIL", DEMO_EMAIL)
    monkeypatch.setenv("DEMO_WORKSPACE_SLUG", "demo-lab")
    monkeypatch.delenv("DEMO_SESSION_HOURS", raising=False)
    commit_workspace("demo-lab", "Demo Lab")
    with SessionLocal() as db:
        ensure_demo_user(db, email=DEMO_EMAIL)
        return db.scalars(select(User.id).where(User.email == DEMO_EMAIL)).one()


def account(email: str = "ada@example.com", **options) -> UUID:
    """Commit one active account with the suite password unless told otherwise."""
    options.setdefault("password", PASSWORD)
    return commit_user(email, **options)


def store_hash(user_id: UUID, password_hash: str | None) -> None:
    """Commit ``password_hash`` as the account's stored hash."""
    with SessionLocal() as db:
        db.get(User, user_id).password_hash = password_hash
        db.commit()


def superseded_hash(password: str) -> str:
    """Return an Argon2 hash of ``password`` made with parameters the policy has replaced."""
    return argon2.using(rounds=1, memory_cost=1024, parallelism=1).hash(password)


def stored_hash(user_id: UUID) -> str | None:
    """Return the account's stored password hash."""
    with SessionLocal() as db:
        return db.get(User, user_id).password_hash


def recovery_token(kind: str, user_id: UUID) -> str:
    """Mint an invite or reset link bound to the account's current credential."""
    with SessionLocal() as db:
        return RECOVERY[kind].issue(db.get(User, user_id)).token


def redeem(client: TestClient, kind: str, token: str, password: str = REPLACEMENT):
    """Post a recovery token and a new password to its route."""
    return client.post(RECOVERY[kind].path, json={"token": token, "password": password})


@dataclass(frozen=True)
class CredentialState:
    """Every row a credential route can add, change or revoke."""

    identity: IdentityState
    access_requests: frozenset


def credential_state() -> CredentialState:
    """Read the identity and access-request tables in a fresh session."""
    with SessionLocal() as db:
        requests = frozenset(
            db.execute(select(AccessRequest.id, AccessRequest.email, AccessRequest.status)).all()
        )
    return CredentialState(identity=identity_state(), access_requests=requests)


def families(user_id: UUID) -> list[UserSession]:
    """Return the account's refresh-token families, oldest first."""
    with SessionLocal() as db:
        return list(
            db.scalars(
                select(UserSession)
                .where(UserSession.user_id == user_id)
                .order_by(UserSession.created_at, UserSession.id)
            )
        )


def live_families(user_id: UUID) -> list[UserSession]:
    """Return the account's unrevoked families."""
    return [family for family in families(user_id) if family.revoked_at is None]


def audit_events(user_id: UUID) -> list[str]:
    """Return the event names of the audit rows about the account, oldest first."""
    with SessionLocal() as db:
        rows = db.scalars(
            select(AuditLog).where(AuditLog.target_id == str(user_id)).order_by(AuditLog.id)
        )
        return [(row.after_json or {}).get("event") for row in rows]


def cookie_headers(response) -> dict[str, str]:
    """Return each Set-Cookie header keyed by cookie name."""
    return {
        header.split("=", 1)[0]: header for header in response.headers.get_list("set-cookie")
    }


def assert_session_cookies(response) -> str:
    """Assert both session cookies were issued with their scopes; return the refresh token."""
    headers = cookie_headers(response)
    assert set(headers) == {JWT_ACCESS_COOKIE, JWT_REFRESH_COOKIE}, headers
    for name, path in ((JWT_ACCESS_COOKIE, "/"), (JWT_REFRESH_COOKIE, "/api/auth")):
        attributes = {part.strip().lower() for part in headers[name].split(";")[1:]}
        assert {f"path={path}", "httponly", "samesite=lax"} <= attributes, headers[name]
    return headers[JWT_REFRESH_COOKIE].split(";", 1)[0].split("=", 1)[1]


def refresh_with(client: TestClient, token: str):
    """Post a refresh carrying exactly ``token`` as the refresh cookie."""
    client.cookies.clear()
    client.cookies.set(JWT_REFRESH_COOKIE, token)
    return client.post(REFRESH)


def coded(response) -> tuple[int, str]:
    """Return a coded refusal's status and code."""
    return response.status_code, response.json()["detail"]["code"]


def lock_user_row(db, user_id: UUID) -> None:
    """Lock the account row until ``db`` ends its transaction."""
    db.execute(text("SELECT 1 FROM users WHERE id = :id FOR UPDATE"), {"id": user_id})


def lock_family_row(db, family_id: UUID) -> None:
    """Lock one session family row until ``db`` ends its transaction."""
    db.execute(text("SELECT 1 FROM user_sessions WHERE id = :id FOR UPDATE"), {"id": family_id})


@contextmanager
def held(lock: Callable[[object], None]) -> Iterator[None]:
    """Hold a lock in another session for the duration of the block."""
    with SessionLocal() as db:
        lock(db)
        try:
            yield
        finally:
            db.rollback()


@contextmanager
def held_until_released(lock: Callable[[object], None]) -> Iterator[Event]:
    """Hold a lock from another thread until the yielded event is set."""
    taken, release = Event(), Event()

    def hold() -> None:
        with SessionLocal() as db:
            lock(db)
            taken.set()
            release.wait(30)
            db.rollback()

    holder = Thread(target=hold)
    holder.start()
    assert taken.wait(10)
    try:
        yield release
    finally:
        release.set()
        holder.join(10)


def release_once_waited(release: Event, *, after: Callable[[], None] = lambda: None) -> Thread:
    """Release a held lock from a thread once a request waits on it and ``after`` ran."""

    def watch() -> None:
        wait_for_a_lock_waiter()
        after()
        release.set()

    watcher = Thread(target=watch)
    watcher.start()
    return watcher


_LOCKING = re.compile(r"\bFOR (UPDATE|SHARE|NO KEY UPDATE|KEY SHARE)\b")


@contextmanager
def before_first_lock(step: Callable[[], None]) -> Iterator[None]:
    """Run ``step`` once, just before the first row-locking statement the app sends."""
    fired = []

    def on_statement(conn, cursor, statement, *args) -> None:
        if not fired and _LOCKING.search(statement):
            fired.append(statement)
            step()

    event.listen(engine, "before_cursor_execute", on_statement)
    try:
        yield
    finally:
        event.remove(engine, "before_cursor_execute", on_statement)
    assert fired, "the route took no row lock"
