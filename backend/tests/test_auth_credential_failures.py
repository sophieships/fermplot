"""A public credential write that fails, times out or deadlocks commits nothing."""

from __future__ import annotations

from threading import Event, Thread

import pytest
from sqlalchemy import event, text

from app.core.identity_reads import AUTH_SERVICE_UNAVAILABLE_DETAIL
from app.db.database import SessionLocal, engine
from tests.factories.credentials import (
    AUTH_BUSY,
    RECOVERY,
    account,
    assert_session_cookies,
    audit_appends_held,
    audit_events,
    coded,
    cookie_headers,
    credential_state,
    families,
    lock_family_row,
    lock_user_row,
    prepared_request,
    recovery_token,
    redeem,
    refresh_with,
    rejecting_inserts,
    sign_in,
)
from tests.factories.credentials import (
    credential_client as credential_client,
)
from tests.factories.credentials import (
    demo_account as demo_account,
)
from tests.factories.users import login_mode as login_mode
from tests.platform_route_support import budget_spent_at_commit, wait_for_a_lock_waiter

pytestmark = [pytest.mark.integration, pytest.mark.core]


@pytest.fixture(autouse=True)
def _budget_beyond_host_speed(monkeypatch):
    # A loaded runner spent the 15 s default on a few statements; no test here pins it.
    monkeypatch.setenv("COMMAND_STATEMENT_TIMEOUT_MS", "180000")


def _assert_unavailable(response) -> None:
    assert response.status_code == 503, response.text
    assert response.json()["detail"] == AUTH_SERVICE_UNAVAILABLE_DETAIL
    assert cookie_headers(response) == {}


def test_a_failed_insert_answers_unavailable_and_writes_nothing(
    credential_client, guarded_database, monkeypatch
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUDIT_STRICT", "false")
    user_id = account()
    for route, table in (
        ("login", "user_sessions"),
        *((kind, table) for kind in RECOVERY for table in ("user_sessions", "audit_logs")),
    ):
        send = prepared_request(credential_client, route, user_id)
        before = credential_state()

        with rejecting_inserts(guarded_database, table):
            response = send()

        _assert_unavailable(response)
        assert credential_state() == before, (route, table)
        assert audit_events(user_id) == [], (route, table)


def test_recovery_waiting_on_its_audit_append_is_busy_and_keeps_the_link(
    credential_client, guarded_database, monkeypatch
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUDIT_STRICT", "false")
    monkeypatch.setenv("COMMAND_LOCK_TIMEOUT_MS", "300")
    user_id = account()
    for kind in RECOVERY:
        token = recovery_token(kind, user_id)
        before = credential_state()

        with audit_appends_held(guarded_database):
            response = redeem(credential_client, kind, token)

        assert coded(response) == AUTH_BUSY
        assert response.headers["Retry-After"] == "1"
        assert credential_state() == before
        assert redeem(credential_client, kind, token).status_code == 200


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


def test_a_credential_command_commits_nothing_out_of_budget_and_ends_at_its_commit(
    credential_client, demo_account
):
    user_id = account()
    committed: set[int] = set()
    after_commit: list[str] = []

    def on_commit(conn) -> None:
        committed.add(id(conn.connection.dbapi_connection))

    def on_statement(conn, cursor, statement, *args) -> None:
        if id(conn.connection.dbapi_connection) in committed:
            after_commit.append(statement)

    # Each recovery replaces the password, so the routes that sign in with it come first.
    for route in ("request_access", "demo", "login", "refresh", "logout", *RECOVERY):
        send = prepared_request(credential_client, route, user_id)
        if route != "logout":
            before = credential_state()
            with budget_spent_at_commit():
                response = send()
            assert coded(response) == AUTH_BUSY, route
            assert response.headers["Retry-After"] == "1", route
            assert credential_state() == before, route

        event.listen(engine, "commit", on_commit)
        event.listen(engine, "before_cursor_execute", on_statement)
        try:
            response = send()
        finally:
            event.remove(engine, "commit", on_commit)
            event.remove(engine, "before_cursor_execute", on_statement)
        assert response.status_code in {200, 202, 204}, (route, response.text)
        assert committed, route
        assert after_commit == [], route
        committed.clear()
