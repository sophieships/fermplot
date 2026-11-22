"""A public credential write that fails, times out or deadlocks commits nothing."""

from __future__ import annotations

from threading import Event, Thread

import pytest
from sqlalchemy import event, text

from app.core.identity_reads import AUTH_SERVICE_UNAVAILABLE_DETAIL
from app.db.database import SessionLocal, engine
from tests.factories.credentials import (
    AUTH_BUSY,
    EACH_RECOVERY,
    PASSWORD,
    account,
    assert_session_cookies,
    audit_events,
    audit_appends_held,
    coded,
    cookie_headers,
    credential_client as credential_client,
    credential_state,
    demo_account as demo_account,
    families,
    lock_family_row,
    lock_user_row,
    prepared_request,
    recovery_token,
    redeem,
    refresh_with,
    rejecting_inserts,
    sign_in,
    store_hash,
    stored_hash,
    superseded_hash,
)
from tests.factories.users import login_mode as login_mode
from tests.platform_route_support import budget_spent_at_commit, wait_for_a_lock_waiter

pytestmark = [pytest.mark.integration, pytest.mark.core]

WRITES = ["login", "refresh", "demo", "invite", "password_reset", "request_access"]


@pytest.fixture(autouse=True)
def _budget_beyond_host_speed(monkeypatch):
    # A loaded runner spent the 15 s default on a few statements; no test here pins it.
    monkeypatch.setenv("COMMAND_STATEMENT_TIMEOUT_MS", "180000")


def _subject(request, route: str):
    return request.getfixturevalue("demo_account") if route == "demo" else account()


def _assert_unavailable(response) -> None:
    assert response.status_code == 503, response.text
    assert response.json()["detail"] == AUTH_SERVICE_UNAVAILABLE_DETAIL
    assert cookie_headers(response) == {}


def _redeem_under(failure, client, kind: str):
    """Redeem a recovery link while ``failure`` holds; return the answer and the link."""
    user_id = account()
    assert_session_cookies(sign_in(client))
    token = recovery_token(kind, user_id)
    before = credential_state()
    with failure:
        response = redeem(client, kind, token)
    assert credential_state() == before
    assert audit_events(user_id) == []
    return response, token


@EACH_RECOVERY
def test_recovery_audit_failure_rolls_back(credential_client, guarded_database, monkeypatch, kind):
    monkeypatch.setenv("AUDIT_STRICT", "false")

    response, token = _redeem_under(
        rejecting_inserts(guarded_database, "audit_logs"), credential_client, kind
    )

    _assert_unavailable(response)
    assert redeem(credential_client, kind, token).status_code == 200


@EACH_RECOVERY
def test_recovery_audit_appends_held_answers_busy_and_rolls_back(
    credential_client, guarded_database, monkeypatch, kind
):
    monkeypatch.setenv("AUDIT_STRICT", "false")
    monkeypatch.setenv("COMMAND_LOCK_TIMEOUT_MS", "300")

    response, token = _redeem_under(audit_appends_held(guarded_database), credential_client, kind)

    assert coded(response) == AUTH_BUSY
    assert response.headers["Retry-After"] == "1"
    assert redeem(credential_client, kind, token).status_code == 200


def test_rehash_audit_failure_rolls_back_the_sign_in(
    credential_client, guarded_database, monkeypatch
):
    monkeypatch.setenv("AUDIT_STRICT", "false")
    user_id = account()
    old = superseded_hash(PASSWORD)
    store_hash(user_id, old)

    with rejecting_inserts(guarded_database, "audit_logs"):
        response = sign_in(credential_client)

    _assert_unavailable(response)
    assert stored_hash(user_id) == old
    assert families(user_id) == []


@pytest.mark.parametrize("route", ["login", "invite", "password_reset"])
def test_credential_database_failure_returns_503_and_writes_nothing(
    credential_client, guarded_database, route
):
    send = prepared_request(credential_client, route, account())
    before = credential_state()

    with rejecting_inserts(guarded_database, "user_sessions"):
        response = send()

    _assert_unavailable(response)
    assert credential_state() == before


@pytest.mark.parametrize("route", WRITES)
def test_credential_total_budget_exhaustion_returns_busy_and_writes_nothing(
    credential_client, request, route
):
    send = prepared_request(credential_client, route, _subject(request, route))
    before = credential_state()

    with budget_spent_at_commit():
        response = send()

    assert coded(response) == AUTH_BUSY
    assert response.headers["Retry-After"] == "1"
    assert credential_state() == before


def test_credential_deadlock_answers_busy_and_writes_nothing(credential_client, monkeypatch):
    # Only deadlock detection may end the wait; a lock timeout would also answer busy.
    monkeypatch.setenv("COMMAND_LOCK_TIMEOUT_MS", "60000")
    user_id = account()
    token = assert_session_cookies(sign_in(credential_client))
    [family] = families(user_id)
    before = credential_state()
    family_locked = Event()

    def lock_in_the_reverse_order() -> None:
        with SessionLocal() as db:
            # The refresh must be the victim: only its 1 s detector may run inside the test.
            db.execute(text("SET LOCAL deadlock_timeout = '30s'"))
            lock_family_row(db, family.id)
            family_locked.set()
            wait_for_a_lock_waiter()
            lock_user_row(db, user_id)
            db.rollback()

    holder = Thread(target=lock_in_the_reverse_order)
    holder.start()
    assert family_locked.wait(10)
    response = refresh_with(credential_client, token)
    holder.join(20)

    assert coded(response) == AUTH_BUSY
    assert credential_state() == before


@pytest.mark.parametrize("route", [*WRITES, "logout"])
def test_credential_commands_issue_no_statement_after_commit(credential_client, request, route):
    send = prepared_request(credential_client, route, _subject(request, route))
    committed: set[int] = set()
    after_commit: list[str] = []

    def on_commit(conn) -> None:
        committed.add(id(conn.connection.dbapi_connection))

    def on_statement(conn, cursor, statement, *args) -> None:
        if id(conn.connection.dbapi_connection) in committed:
            after_commit.append(statement)

    event.listen(engine, "commit", on_commit)
    event.listen(engine, "before_cursor_execute", on_statement)
    try:
        response = send()
    finally:
        event.remove(engine, "commit", on_commit)
        event.remove(engine, "before_cursor_execute", on_statement)

    assert response.status_code in {200, 202, 204}, response.text
    assert committed
    assert after_commit == []
