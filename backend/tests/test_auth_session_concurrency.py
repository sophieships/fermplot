"""PostgreSQL regression coverage for credential and refresh transaction fences."""

import inspect
from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from threading import Event
from time import monotonic
from uuid import uuid4

import pytest
from fastapi import HTTPException, Response
from sqlalchemy import create_engine, func, text
from sqlalchemy.orm import Session

from app.api.endpoints import auth, auth_recovery
from app.core.auth import ROTATION_GRACE
from app.core.passwords import verify_password
from app.models.domain import SessionRevocationReason, User, UserSession
from app.schemas.access_requests import AcceptInviteRequest
from app.schemas.auth_credentials import LoginRequest
from app.schemas.password_reset import PasswordResetRequest
from app.services import access_requests, password_reset, sessions, users
from tests.password_fixtures import suite_password_hash

pytestmark = pytest.mark.integration
OLD_PASSWORD = "original-password-for-race"
NEW_PASSWORD = "replacement-password-for-race"


@pytest.fixture
def auth_engine(guarded_database, monkeypatch):
    monkeypatch.setenv("AUTH_MODE", "jwt")
    monkeypatch.setenv("JWT_SECRET", "synthetic-auth-concurrency-secret-at-least-32-characters")
    engine = create_engine(
        guarded_database.database_url,
        connect_args={"options": "-c lock_timeout=10000 -c statement_timeout=15000"},
    )
    yield engine
    engine.dispose()


def _account(engine):
    with Session(engine) as db:
        user = User(
            email=f"race-{uuid4().hex}@example.com",
            display_name="Race",
            is_active=True,
            password_hash=suite_password_hash(OLD_PASSWORD),
        )
        db.add(user)
        db.commit()
        return user.id, user.email


@pytest.mark.parametrize("replacement_first", [True, False])
def test_login_password_replacement_fence(
    auth_engine, monkeypatch, replacement_first, http_request
):
    user_id, email = _account(auth_engine)
    reached = Event()
    proceed = Event()
    replacement_pid = Queue()
    monkeypatch.setattr(auth, "needs_rehash", lambda _: True)
    original = auth.verify_password if replacement_first else auth.start_session

    def pause(*args, **kwargs):
        result = original(*args, **kwargs)
        reached.set()
        assert proceed.wait(10)
        return result

    monkeypatch.setattr(auth, "verify_password" if replacement_first else "start_session", pause)

    def login():
        with Session(auth_engine) as db:
            try:
                inspect.unwrap(auth.login)(
                    request=http_request(path="/api/auth/me"),
                    response=Response(),
                    credentials=LoginRequest(email=email, password=OLD_PASSWORD),
                    db=db,
                )
            except HTTPException as refusal:
                return refusal
            return None

    def replace():
        with Session(auth_engine) as db:
            replacement_pid.put(db.connection().connection.driver_connection.info.backend_pid)
            users.update_user(db, user_id, password=NEW_PASSWORD)
            sessions.revoke_all_sessions_for_user(
                db, user_id, reason=SessionRevocationReason.PASSWORD_CHANGED
            )
            db.commit()

    with ThreadPoolExecutor(max_workers=2) as pool:
        signing_in = pool.submit(login)
        try:
            assert reached.wait(10)
            if replacement_first:
                replace()
            else:
                replacement = pool.submit(replace)
                _wait_for_database_lock(auth_engine, replacement_pid.get(timeout=10))
        finally:
            proceed.set()
        outcome = signing_in.result(timeout=15)
        if replacement_first:
            assert isinstance(outcome, HTTPException)
            assert outcome.status_code == 401
        else:
            assert outcome is None
            replacement.result(timeout=15)
    with Session(auth_engine) as db:
        assert verify_password(NEW_PASSWORD, db.get_one(User, user_id).password_hash)
        families = db.query(UserSession).filter(UserSession.user_id == user_id).all()
        assert len(families) == (0 if replacement_first else 1)
        assert all(
            family.revoked_reason == SessionRevocationReason.PASSWORD_CHANGED for family in families
        )


def _wait_for_database_lock(engine, pid):
    deadline = monotonic() + 10
    with engine.connect() as connection:
        while monotonic() < deadline:
            if connection.scalar(text("SELECT cardinality(pg_blocking_pids(:pid))"), {"pid": pid}):
                return
            Event().wait(0.01)
    pytest.fail(f"PostgreSQL session {pid} did not wait for the transaction fence")


@pytest.mark.parametrize(
    ("kind", "refusal_code"),
    [("invite", "invalid_invite"), ("password_reset", "invalid_password_reset")],
)
def test_recovery_link_has_one_winner(auth_engine, kind, refusal_code, http_request):
    user_id, _ = _account(auth_engine)
    endpoint = inspect.unwrap(
        auth_recovery.accept_invite if kind == "invite" else auth_recovery.reset_password
    )
    payload_type = AcceptInviteRequest if kind == "invite" else PasswordResetRequest
    pids = Queue()
    with Session(auth_engine) as db:
        user = users.lock_user(db, user_id)
        issue = (
            access_requests.issue_invite
            if kind == "invite"
            else password_reset.issue_password_reset
        )
        token = issue(user).token
        old_family, _ = sessions.start_session(db, user, request=None)
        old_family_id = old_family.id
        db.commit()
        users.lock_user(db, user_id)

        def redeem(index):
            with Session(auth_engine) as contender:
                cached_user = contender.get_one(User, user_id)
                pids.put(contender.connection().connection.driver_connection.info.backend_pid)
                try:
                    endpoint(
                        request=http_request(path="/api/auth/me"),
                        response=Response(),
                        payload=payload_type(token=token, password=f"{NEW_PASSWORD}-{index}"),
                        db=contender,
                    )
                except HTTPException as refusal:
                    return refusal
                assert cached_user.id == user_id
                return index

        with ThreadPoolExecutor(max_workers=2) as pool:
            attempts = [pool.submit(redeem, index) for index in range(2)]
            try:
                for _ in attempts:
                    _wait_for_database_lock(auth_engine, pids.get(timeout=10))
            finally:
                db.commit()
            outcomes = [attempt.result(timeout=15) for attempt in attempts]
    (winner,) = [outcome for outcome in outcomes if isinstance(outcome, int)]
    (refusal,) = [outcome for outcome in outcomes if isinstance(outcome, HTTPException)]
    assert refusal.status_code == 400
    assert refusal.detail == {"code": refusal_code}
    with Session(auth_engine) as db:
        assert verify_password(f"{NEW_PASSWORD}-{winner}", db.get_one(User, user_id).password_hash)
        families = db.query(UserSession).filter(UserSession.user_id == user_id).all()
        assert len(families) == 2
        assert (
            db.get_one(UserSession, old_family_id).revoked_reason
            == SessionRevocationReason.PASSWORD_CHANGED
        )
        assert sum(family.revoked_at is None for family in families) == 1


def test_refresh_rotation_serializes_stale_session_reads(auth_engine):
    from datetime import timedelta

    from app.core.tokens import TokenType, decode_token

    user_id, _ = _account(auth_engine)
    pids = Queue()
    with Session(auth_engine) as db:
        family, token = sessions.start_session(db, db.get(User, user_id), request=None)
        family_id = family.id
        db.commit()
        sessions._load_session(db, family_id)
        claims = decode_token(token, TokenType.REFRESH)

        def rotate():
            with Session(auth_engine) as contender:
                cached_family = contender.get_one(UserSession, family_id)
                pids.put(contender.connection().connection.driver_connection.info.backend_pid)
                successor = sessions.rotate_session(contender, claims)
                contender.commit()
                assert cached_family.id == family_id
                return decode_token(successor, TokenType.REFRESH)

        with ThreadPoolExecutor(max_workers=2) as pool:
            attempts = [pool.submit(rotate) for _ in range(2)]
            try:
                for _ in attempts:
                    _wait_for_database_lock(auth_engine, pids.get(timeout=10))
            finally:
                db.commit()
            successors = [attempt.result(timeout=15) for attempt in attempts]
    with Session(auth_engine) as db:
        family = db.get_one(UserSession, family_id)
        assert {successor.token_id for successor in successors} == {family.current_token_id}
        assert (
            decode_token(sessions.rotate_session(db, claims), TokenType.REFRESH).token_id
            == family.current_token_id
        )
        db.commit()
        following = []
        for successor in successors:
            following.append(
                decode_token(sessions.rotate_session(db, successor), TokenType.REFRESH).token_id
            )
            db.commit()
        assert following[0] == following[1]
        assert family.revoked_at is None
        family.last_rotated_at = func.now() - ROTATION_GRACE - timedelta(seconds=1)
        db.commit()
        with pytest.raises(sessions.SessionReuseError):
            sessions.rotate_session(db, successors[0])
        db.commit()
    with Session(auth_engine) as db:
        assert (
            db.get_one(UserSession, family_id).revoked_reason
            == SessionRevocationReason.REUSE_DETECTED
        )


def test_concurrent_admin_deactivation_preserves_a_password_capable_admin(auth_engine):
    from app.models.domain import Role, UserRole

    user_ids = [_account(auth_engine)[0] for _ in range(2)]
    pids = Queue()
    with Session(auth_engine) as db:
        admin_role = db.query(Role).filter(Role.name == "admin").one()
        passwordless = User(
            email="passwordless-admin@example.com",
            display_name="Seed persona",
            is_active=True,
            password_hash=None,
        )
        db.add(passwordless)
        db.flush()
        for user_id in [*user_ids, passwordless.id]:
            db.add(UserRole(user_id=user_id, role_id=admin_role.id))
        for user_id in user_ids:
            sessions.start_session(db, db.get(User, user_id), request=None)
        db.commit()
        db.query(Role).filter(Role.id == admin_role.id).with_for_update().one()

        def deactivate(user_id):
            with Session(auth_engine) as contender:
                cached_users = [contender.get(User, account_id) for account_id in user_ids]
                pids.put(contender.connection().connection.driver_connection.info.backend_pid)
                user = next(user for user in cached_users if user.id == user_id)
                try:
                    users.update_user(contender, user.id, is_active=False)
                except users.LastPlatformAdminError:
                    return None
                sessions.revoke_all_sessions_for_user(
                    contender, user_id, reason=SessionRevocationReason.DEACTIVATED
                )
                contender.commit()
                return user_id

        with ThreadPoolExecutor(max_workers=2) as pool:
            attempts = [pool.submit(deactivate, user_id) for user_id in user_ids]
            try:
                for _ in attempts:
                    _wait_for_database_lock(auth_engine, pids.get(timeout=10))
            finally:
                db.commit()
            deactivated = [
                result for attempt in attempts if (result := attempt.result(timeout=15)) is not None
            ]
    assert len(deactivated) == 1
    with Session(auth_engine) as db:
        for user_id in user_ids:
            user = db.get_one(User, user_id)
            assert user.is_active is (user_id not in deactivated)
            family = db.query(UserSession).filter(UserSession.user_id == user_id).one()
            assert (family.revoked_reason == SessionRevocationReason.DEACTIVATED) is (
                user_id in deactivated
            )
