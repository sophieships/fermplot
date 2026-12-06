"""Platform commands re-check live platform-admin authority, serialize and stay bounded."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from threading import Event
from time import monotonic, sleep
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, delete, select, text, update
from sqlalchemy.orm import Session

from app.api.command_routes import run_platform_command
from app.db.transaction_budget import TransactionBudgetExceeded
from app.kernel.refusals import Refusal
from app.models.domain import ServicePrincipalRole, User, UserRole, UserSession
from app.schemas.auth import DelegatedGrant
from app.services.users import lock_user
from tests.factories.platform_admins import create_platform_admin, create_platform_admin_service
from tests.factories.users import lapse_family

pytestmark = [pytest.mark.core, pytest.mark.integration]

_BUSY = (409, {"code": "command_busy"}, {"Retry-After": "1"})
_ADMIN_REQUIRED = (403, {"code": "platform_admin_required"}, None)
_REVOKED = (401, {"code": "credential_revoked"}, None)
_COMMITTED = (200, None, None)
_IDENTITY_LOCK_KEY = 1388


@pytest.fixture
def platform(guarded_database, monkeypatch):
    monkeypatch.delenv("COMMAND_LOCK_TIMEOUT_MS", raising=False)
    monkeypatch.delenv("COMMAND_STATEMENT_TIMEOUT_MS", raising=False)
    engine = create_engine(guarded_database.database_url)
    with Session(engine) as db:
        first = create_platform_admin(db, "first-admin")
        second = create_platform_admin(db, "second-admin")
        db.commit()
    try:
        yield engine, first, second
    finally:
        engine.dispose()


def _outcome(db, actor, handler, **options):
    try:
        run_platform_command(db, actor, operation="user.update", handler=handler, **options)
    except HTTPException as exc:
        return exc.status_code, exc.detail, exc.headers
    except Refusal as exc:
        return exc.status, exc.detail, exc.headers
    return _COMMITTED


def _rename(db, user_id, name):
    lock_user(db, user_id).display_name = name


def _name(engine, user_id):
    with Session(engine) as db:
        return db.get(User, user_id).display_name


def _write(engine, statement):
    with Session(engine) as db:
        db.execute(statement)
        db.commit()


def _wait_until(deadline):
    while monotonic() < deadline:
        pass


def test_platform_command_commits_the_handler_and_returns_its_result(platform):
    engine, first, second = platform
    with Session(engine) as db:
        result = run_platform_command(
            db,
            first,
            operation="user.update",
            handler=lambda deadline: _rename(db, second.id, "renamed") or "done",
        )
    assert result == "done"
    assert _name(engine, second.id) == "renamed"


def test_service_principal_admin_commits_through_its_own_grant(platform):
    engine, _, second = platform
    with Session(engine) as db:
        service = create_platform_admin_service(db, "automation")
        db.commit()
    with Session(engine) as db:
        assert _outcome(db, service, lambda deadline: _rename(db, second.id, "by-service")) == (
            _COMMITTED
        )
    assert _name(engine, second.id) == "by-service"

    _write(
        engine,
        delete(ServicePrincipalRole).where(ServicePrincipalRole.service_principal_id == service.id),
    )
    with Session(engine) as db:
        assert _outcome(db, service, lambda deadline: _rename(db, second.id, "stale")) == (
            _ADMIN_REQUIRED
        )
    assert _name(engine, second.id) == "by-service"


def test_actor_who_lost_the_grant_after_admission_is_refused_and_writes_nothing(platform):
    engine, first, second = platform
    _write(engine, delete(UserRole).where(UserRole.user_id == first.id))
    with Session(engine) as db:
        outcome = _outcome(db, first, lambda deadline: _rename(db, second.id, "stale"))
    assert outcome == _ADMIN_REQUIRED
    assert _name(engine, second.id) == "second-admin"


def _revoke_session(engine, actor):
    _write(
        engine,
        update(UserSession)
        .where(UserSession.id == actor.session_id)
        .values(revoked_at=datetime.now(timezone.utc), revoked_reason="logout"),
    )
    return actor


def _deactivate(engine, actor):
    _write(engine, update(User).where(User.id == actor.id).values(is_active=False))
    return actor


def _delegate(engine, actor):
    grant = DelegatedGrant(
        credential_id=uuid4(),
        fingerprint="fp",
        workspace_id=uuid4(),
        role_ceiling="admin",
        resource_mode="workspace",
        scopes=frozenset(),
        run_ids=frozenset(),
        expires_at=actor.credential_expires_at,
    )
    return actor.model_copy(update={"credential_type": "delegated", "delegated": grant})


def _unknown_identity(engine, actor):
    return actor.model_copy(update={"id": uuid4()})


def _lapse_session(engine, actor):
    with Session(engine) as db:
        lapse_family(db, actor.session_id)
        db.commit()
    return actor


@pytest.mark.parametrize(
    "lose_authority",
    [_revoke_session, _deactivate, _delegate, _unknown_identity, _lapse_session],
)
def test_a_platform_credential_that_is_no_longer_live_answers_401(platform, lose_authority):
    engine, first, second = platform
    actor = lose_authority(engine, first)
    with Session(engine) as db:
        outcome = _outcome(db, actor, lambda deadline: _rename(db, second.id, "stale"))
    assert outcome == _REVOKED
    assert _name(engine, second.id) == "second-admin"


def test_development_principal_without_a_credential_keeps_the_disabled_auth_branch(
    platform, monkeypatch
):
    engine, first, second = platform
    unauthenticated = first.model_copy(update={"credential_type": None, "session_id": None})
    monkeypatch.setenv("AUTH_MODE", "api_key")
    with Session(engine) as db:
        assert _outcome(db, unauthenticated, lambda deadline: None) == _REVOKED
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    with Session(engine) as db:
        outcome = _outcome(db, unauthenticated, lambda deadline: _rename(db, second.id, "dev"))
    assert outcome == _COMMITTED
    assert _name(engine, second.id) == "dev"


def test_platform_command_waiting_past_the_lock_timeout_is_busy(platform, monkeypatch):
    engine, first, second = platform
    monkeypatch.setenv("COMMAND_LOCK_TIMEOUT_MS", "150")
    with Session(engine) as blocker, Session(engine) as db:
        lock_user(blocker, second.id)
        outcome = _outcome(db, first, lambda deadline: _rename(db, second.id, "late"))
        blocker.rollback()
    assert outcome == _BUSY
    assert _name(engine, second.id) == "second-admin"


def test_handler_receives_the_platform_budget_deadline(platform, monkeypatch):
    engine, first, second = platform
    monkeypatch.setenv("COMMAND_STATEMENT_TIMEOUT_MS", "40000")
    remaining = []

    def past_the_deadline(deadline):
        remaining.append(deadline - monotonic())
        _rename(db, second.id, "overrun")
        raise TransactionBudgetExceeded()

    with Session(engine) as db:
        outcome = _outcome(db, first, past_the_deadline)
    assert 20 < remaining[0] <= 40
    assert outcome == _BUSY
    assert _name(engine, second.id) == "second-admin"


def test_statement_past_the_platform_budget_is_busy_and_commits_nothing(platform, monkeypatch):
    engine, first, second = platform
    monkeypatch.setenv("COMMAND_STATEMENT_TIMEOUT_MS", "300")

    def query_at_the_deadline(deadline):
        _rename(db, second.id, "overrun")
        _wait_until(deadline)
        db.execute(text("SELECT 1"))

    with Session(engine) as db:
        outcome = _outcome(db, first, query_at_the_deadline)
    assert outcome == _BUSY
    assert _name(engine, second.id) == "second-admin"


def test_error_policy_translates_after_the_rollback(platform):
    engine, first, second = platform
    seen_by_policy = []

    @contextmanager
    def policy():
        try:
            yield
        except LookupError as exc:
            seen_by_policy.append(db.scalar(select(User.display_name).where(User.id == second.id)))
            raise HTTPException(404, detail={"code": "user_not_found"}) from exc

    def rename_then_fail(deadline):
        _rename(db, second.id, "half-done")
        db.flush()
        raise LookupError("target vanished")

    with Session(engine) as db:
        outcome = _outcome(db, first, rename_then_fail, errors=policy())
    assert outcome == (404, {"code": "user_not_found"}, None)
    assert seen_by_policy == ["second-admin"]
    assert _name(engine, second.id) == "second-admin"


def test_a_lock_held_on_the_admin_role_does_not_block_a_platform_command(platform, monkeypatch):
    engine, first, second = platform
    monkeypatch.setenv("COMMAND_LOCK_TIMEOUT_MS", "150")
    with Session(engine) as blocker, Session(engine) as db:
        blocker.execute(text("SELECT id FROM roles WHERE name = 'admin' FOR UPDATE"))
        outcome = _outcome(db, first, lambda deadline: _rename(db, second.id, "unblocked"))
        blocker.rollback()
    assert outcome == _COMMITTED
    assert _name(engine, second.id) == "unblocked"


def test_access_expiring_during_the_handler_commits_while_the_session_lives(platform):
    engine, first, second = platform
    expires_at = datetime.now(timezone.utc) + timedelta(milliseconds=200)
    actor = first.model_copy(update={"credential_expires_at": expires_at})

    def rename_past_the_expiry(deadline):
        _rename(db, second.id, "after-expiry")
        sleep(0.3)

    with Session(engine) as db:
        outcome = _outcome(db, actor, rename_past_the_expiry)
    assert outcome == _COMMITTED
    assert _name(engine, second.id) == "after-expiry"


def test_serializer_past_the_statement_timeout_is_busy(platform, monkeypatch):
    engine, first, second = platform
    monkeypatch.setenv("COMMAND_STATEMENT_TIMEOUT_MS", "300")

    def slow_serializer():
        db.execute(text("SELECT pg_sleep(0.6)"))

    with Session(engine) as db:
        outcome = _outcome(
            db, first, lambda deadline: _rename(db, second.id, "late"), serializer=slow_serializer
        )
    assert outcome == _BUSY
    assert _name(engine, second.id) == "second-admin"


def test_two_admins_demoting_each_other_run_one_after_the_other(
    platform, guarded_database, monkeypatch
):
    engine, first, second = platform
    # Only deadlock detection may end a wait here; a lock timeout would also answer 409.
    monkeypatch.setenv("COMMAND_LOCK_TIMEOUT_MS", "60000")
    monkeypatch.setenv("COMMAND_STATEMENT_TIMEOUT_MS", "60000")
    pids, in_handler = {}, {first.id: Event(), second.id: Event()}
    probe_engine = create_engine(guarded_database.database_url)

    def wait_for(peer):
        give_up = monotonic() + 10
        with probe_engine.connect() as probe:
            while not in_handler[peer.id].is_set():
                waiting = (
                    peer.id in pids
                    and probe.execute(
                        text(
                            "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE pid = :pid AND NOT granted)"
                        ),
                        {"pid": pids[peer.id]},
                    ).scalar_one()
                )
                probe.rollback()
                if waiting:
                    return
                assert monotonic() < give_up, "the peer neither entered its handler nor waited"
                sleep(0.01)

    def demote(actor, target):
        def handler(deadline):
            in_handler[actor.id].set()
            wait_for(target)
            lock_user(db, target.id)
            db.execute(delete(UserRole).where(UserRole.user_id == target.id))

        def identity_lock():
            db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _IDENTITY_LOCK_KEY})

        with Session(engine) as db:
            pids[actor.id] = db.execute(text("SELECT pg_backend_pid()")).scalar_one()
            return _outcome(db, actor, handler, serializer=identity_lock)

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = sorted(
                [pool.submit(demote, first, second), pool.submit(demote, second, first)],
                key=lambda future: future.result()[0],
            )
            outcomes = [future.result() for future in outcomes]
    finally:
        probe_engine.dispose()

    assert outcomes == [_COMMITTED, _ADMIN_REQUIRED]
    with Session(engine) as db:
        admins = set(db.scalars(select(UserRole.user_id)))
    assert len(admins & {first.id, second.id}) == 1
