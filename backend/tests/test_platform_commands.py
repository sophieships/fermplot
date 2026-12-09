"""Platform commands serialize and commit under the command budget."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from time import monotonic, sleep

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from app.db.transaction_budget import TransactionBudgetExceeded
from app.kernel.refusals import Refusal
from app.models.domain import User
from app.services.global_commands import run_global_command
from app.services.users import lock_user
from tests.factories.platform_admins import create_platform_admin

pytestmark = [pytest.mark.core, pytest.mark.integration]

_BUSY = (409, {"code": "command_busy"}, {"Retry-After": "1"})
_COMMITTED = (200, None, None)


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
        run_global_command(db, actor, audit_operation="user.update", handler=handler, **options)
    except HTTPException as exc:
        return exc.status_code, exc.detail, exc.headers
    except Refusal as exc:
        return exc.status, exc.detail, exc.headers
    return _COMMITTED


def _rename(db, user_id, name):
    lock_user(db, user_id).display_name = name


def _name(engine, user_id):
    with Session(engine) as db:
        return db.get_one(User, user_id).display_name


def _wait_until(deadline):
    while monotonic() < deadline:
        pass


def test_platform_command_commits_the_handler_and_returns_its_result(platform):
    engine, first, second = platform
    with Session(engine) as db:
        result = run_global_command(
            db,
            first,
            audit_operation="user.update",
            handler=lambda deadline: _rename(db, second.id, "renamed") or "done",
        )
    assert result == "done"
    assert _name(engine, second.id) == "renamed"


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
