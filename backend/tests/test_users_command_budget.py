"""Users writes under the command budget, the identity lock and a race with other sessions."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import create_engine, delete, event, text

from app.api.endpoints import users as users_endpoint
from app.db.database import SessionLocal, engine
from app.models.domain import User
from app.services import users as users_service
from tests.factories.access_requests import (
    admin as admin,
)
from tests.factories.access_requests import (
    admin_client as admin_client,
)
from tests.factories.access_requests import (
    mail as mail,
)
from tests.factories.users import (
    EACH_WRITE,
    MEMBER_PASSWORD,
    WRITES,
    commit_targets,
    commit_user,
    identity_state,
    memberships,
    set_password,
    user_audit_rows,
    user_path,
)
from tests.platform_route_support import (
    BUSY,
    before_call,
    budget_spent_at_commit,
    refusal,
    wait_for_a_lock_waiter,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("jwt_session_mode")]


def _busy_and_unchanged(response, before) -> None:
    assert refusal(response) == BUSY
    assert response.headers["Retry-After"] == "1"
    assert identity_state() == before


@EACH_WRITE
@pytest.mark.parametrize("audit_strict", ["true", "false"])
def test_user_admin_write_waiting_on_its_audit_append_is_busy_and_commits_nothing(
    admin_client, guarded_database, mail, monkeypatch, write, audit_strict
):
    monkeypatch.setenv("COMMAND_LOCK_TIMEOUT_MS", "300")
    if audit_strict == "false":
        monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUDIT_STRICT", audit_strict)
    targets = commit_targets()
    before = identity_state()
    owner = create_engine(guarded_database.migration_database_url)
    try:
        with owner.connect() as blocker:
            blocker.execute(text("LOCK TABLE audit_logs IN SHARE MODE"))
            response = WRITES[write](admin_client, targets)
            blocker.rollback()
    finally:
        owner.dispose()

    _busy_and_unchanged(response, before)
    mail.assert_not_called()


@pytest.mark.parametrize("write", ["update", "invite", "grant", "revoke"])
def test_user_admin_write_waits_for_the_target_account_lock(admin_client, mail, monkeypatch, write):
    monkeypatch.setenv("COMMAND_LOCK_TIMEOUT_MS", "300")
    targets = commit_targets()
    target = targets.invitee if write == "invite" else targets.user
    before = identity_state()

    with SessionLocal() as holder:
        holder.execute(text("SELECT id FROM users WHERE id = :id FOR UPDATE"), {"id": target})
        response = WRITES[write](admin_client, targets)
        holder.rollback()

    _busy_and_unchanged(response, before)
    mail.assert_not_called()


def test_user_admin_write_statement_timeout_commits_nothing(admin_client, monkeypatch):
    monkeypatch.setenv("COMMAND_STATEMENT_TIMEOUT_MS", "300")
    original = users_endpoint.load_user_profile

    def slow_profile(db, user):
        db.execute(text("SELECT pg_sleep(1)"))
        return original(db, user)

    monkeypatch.setattr(users_endpoint, "load_user_profile", slow_profile)
    targets = commit_targets()
    before = identity_state()

    _busy_and_unchanged(WRITES["update"](admin_client, targets), before)


@EACH_WRITE
def test_user_admin_write_budget_expiry_at_commit_commits_nothing(admin_client, mail, write):
    targets = commit_targets()
    before = identity_state()

    with budget_spent_at_commit():
        response = WRITES[write](admin_client, targets)

    _busy_and_unchanged(response, before)
    mail.assert_not_called()


def test_racing_first_grants_of_one_membership_leave_one_row(admin_client, monkeypatch):
    targets = commit_targets()
    grant = WRITES["grant"]
    held = []

    def hold_the_first_grant() -> None:
        if not held:
            held.append(pool.submit(grant, admin_client, targets))
            wait_for_a_lock_waiter()

    before_call(monkeypatch, users_endpoint, "assign_recorded_membership", hold_the_first_grant)
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = grant(admin_client, targets)
        second = held[0].result(timeout=10)

    assert (first.status_code, second.status_code) == (200, 200), (first.text, second.text)
    assert memberships(targets.user)[targets.open] == ("viewer", True)
    assigned = [
        row for row in user_audit_rows() if row.after_json["event"] == "membership_assigned"
    ]
    assert len(assigned) == 1


def test_patch_of_a_user_deleted_after_admission_is_not_found(admin_client, monkeypatch):
    user_id = commit_user()

    def delete_target() -> None:
        with SessionLocal() as db:
            db.execute(delete(User).where(User.id == user_id))
            db.commit()

    before_call(monkeypatch, users_service, "lock_user", delete_target)
    response = admin_client.patch(user_path(user_id), json={"display_name": "Renamed"})

    assert refusal(response) == (404, "user_not_found")
    assert user_audit_rows() == []


def test_patch_audit_before_reflects_the_locked_row(admin_client, monkeypatch):
    user_id = commit_user()
    before_call(
        monkeypatch, users_service, "lock_user", lambda: set_password(user_id, MEMBER_PASSWORD)
    )

    response = admin_client.patch(user_path(user_id), json={"display_name": "Renamed"})

    assert response.status_code == 200, response.text
    [row] = user_audit_rows()
    assert row.before_json["password_set"] is True


@EACH_WRITE
def test_user_admin_write_response_is_built_before_commit(admin_client, mail, write):
    targets = commit_targets()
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
        response = WRITES[write](admin_client, targets)
    finally:
        event.remove(engine, "commit", on_commit)
        event.remove(engine, "before_cursor_execute", on_statement)

    assert response.status_code in (200, 201), response.text
    assert after_commit == []
