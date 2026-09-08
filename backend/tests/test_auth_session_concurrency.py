"""PostgreSQL regression coverage for credential and refresh transaction fences."""

import inspect
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import uuid4

import pytest
from fastapi import HTTPException, Response
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.api.endpoints import auth
from app.core.passwords import hash_password, verify_password
from app.models.domain import User, UserSession
from app.schemas.auth_credentials import LoginRequest
from app.services import sessions, users
from tests.test_auth_api import _make_request

pytestmark = pytest.mark.integration
OLD_PASSWORD = "original-password-for-race"
NEW_PASSWORD = "replacement-password-for-race"


@pytest.fixture
def auth_engine(guarded_database, monkeypatch):
    monkeypatch.setenv("AUTH_MODE", "jwt")
    monkeypatch.setenv("JWT_SECRET", "synthetic-auth-concurrency-secret-at-least-32-characters")
    engine = create_engine(guarded_database.database_url, connect_args={"options": "-c lock_timeout=10000 -c statement_timeout=15000"})
    yield engine
    engine.dispose()


def _account(engine):
    with Session(engine) as db:
        user = User(email=f"race-{uuid4().hex}@example.com", display_name="Race", is_active=True, password_hash=hash_password(OLD_PASSWORD))
        db.add(user)
        db.commit()
        return user.id, user.email


@pytest.mark.parametrize("replacement_first", [True, False])
def test_login_password_replacement_fence(auth_engine, monkeypatch, replacement_first):
    user_id, email = _account(auth_engine)
    reached = Event()
    proceed = Event()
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
                inspect.unwrap(auth.login)(request=_make_request(), response=Response(), credentials=LoginRequest(email=email, password=OLD_PASSWORD), db=db)
            except HTTPException as exc:
                assert exc.status_code == 401
                return False
            return True

    def replace():
        with Session(auth_engine) as db:
            user = db.get(User, user_id)
            users.update_user(db, user, password=NEW_PASSWORD)
            sessions.revoke_all_sessions_for_user(db, user_id, reason=sessions.REASON_PASSWORD_CHANGED)
            db.commit()

    with ThreadPoolExecutor(max_workers=2) as pool:
        signing_in = pool.submit(login)
        try:
            assert reached.wait(10)
            if replacement_first:
                replace()
            else:
                replacement = pool.submit(replace)
        finally:
            proceed.set()
        assert signing_in.result(timeout=15) is not replacement_first
        if not replacement_first:
            replacement.result(timeout=15)
    with Session(auth_engine) as db:
        assert verify_password(NEW_PASSWORD, db.get(User, user_id).password_hash)
        families = db.query(UserSession).filter(UserSession.user_id == user_id).all()
        assert len(families) == (0 if replacement_first else 1)
        assert all(family.revoked_reason == sessions.REASON_PASSWORD_CHANGED for family in families)
