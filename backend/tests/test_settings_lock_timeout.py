"""A setting update is bounded by the command budget and serialized on its own row."""

from concurrent.futures import ThreadPoolExecutor
from time import monotonic, sleep

import pytest
from sqlalchemy import create_engine, select, text

from app.db.database import SessionLocal
from app.models.domain import AuditLog
from app.models.settings import SystemSetting
from tests.factories.platform_admins import commit_platform_admin
from tests.platform_route_support import (
    BUSY,
    budget_spent_after,
    budget_spent_at_commit,
    refusal,
)

pytestmark = pytest.mark.integration

_TIMEZONE = "/api/settings/default_timezone"
_HOLD_ROW = "SELECT 1 FROM system_settings WHERE key = 'default_timezone' FOR UPDATE"
_LOCK_WAITER = text(
    "SELECT EXISTS (SELECT 1 FROM pg_locks JOIN pg_stat_activity USING (pid) "
    "WHERE NOT granted AND datname = current_database())"
)


@pytest.fixture
def admin_client(requires_postgres, api_client):
    return api_client(principal=commit_platform_admin("Platform Admin"))


def _audit_rows():
    with SessionLocal() as db:
        return db.scalars(
            select(AuditLog).where(AuditLog.target_type == "system_setting").order_by(AuditLog.id)
        ).all()


def _committed() -> tuple:
    with SessionLocal() as db:
        return db.get(SystemSetting, "default_timezone").value, len(_audit_rows())


@pytest.mark.parametrize("moment", ["between_statements", "at_commit"])
def test_setting_update_past_the_total_budget_is_busy_and_commits_nothing(
    admin_client, moment
):
    spent = (
        budget_spent_after("FROM system_settings") if moment == "between_statements"
        else budget_spent_at_commit()
    )
    with spent:
        response = admin_client.put(_TIMEZONE, json={"value": "Europe/Berlin"})

    assert refusal(response) == BUSY
    assert response.headers["Retry-After"] == "1"
    assert _committed() == ("UTC", 0)
    retry = admin_client.put(_TIMEZONE, json={"value": "Europe/Berlin"})
    assert retry.status_code == 200, retry.text


@pytest.mark.parametrize(
    "held",
    [_HOLD_ROW, "SELECT id FROM audit_chain_head WHERE id = 1 FOR UPDATE"],
    ids=["setting_row", "audit_chain_head"],
)
def test_setting_update_waiting_past_the_lock_timeout_is_busy_and_commits_nothing(
    admin_client, guarded_database, monkeypatch, held
):
    monkeypatch.setenv("COMMAND_LOCK_TIMEOUT_MS", "150")
    owner = create_engine(guarded_database.migration_database_url)
    try:
        with owner.connect() as blocker:
            blocker.execute(text(held))
            response = admin_client.put(_TIMEZONE, json={"value": "Europe/Berlin"})
            blocker.rollback()
    finally:
        owner.dispose()

    assert refusal(response) == BUSY
    assert response.headers["Retry-After"] == "1"
    assert _committed() == ("UTC", 0)
    retry = admin_client.put(_TIMEZONE, json={"value": "Europe/Berlin"})
    assert retry.status_code == 200, retry.text
    assert _committed() == ("Europe/Berlin", 1)


def test_setting_update_waiting_on_a_concurrent_write_records_that_write_as_before(
    admin_client,
):
    with SessionLocal() as blocker, ThreadPoolExecutor(max_workers=1) as pool:
        blocker.execute(text(_HOLD_ROW))
        blocker.get(SystemSetting, "default_timezone").value = "America/New_York"
        blocker.flush()
        pending = pool.submit(admin_client.put, _TIMEZONE, json={"value": "Europe/Berlin"})
        _wait_for_a_lock_waiter()
        blocker.commit()
        response = pending.result(timeout=10)

    assert response.status_code == 200, response.text
    (row,) = _audit_rows()
    assert row.before_json == {"value": "America/New_York"}
    assert row.after_json == {"value": "Europe/Berlin"}


def _wait_for_a_lock_waiter() -> None:
    give_up = monotonic() + 10
    while True:
        with SessionLocal() as probe:
            if probe.execute(_LOCK_WAITER).scalar_one():
                return
        assert monotonic() < give_up, "the update never waited on the held row"
        sleep(0.01)
