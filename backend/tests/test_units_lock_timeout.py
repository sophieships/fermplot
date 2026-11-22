"""A unit edit is bounded by the command budget, never commits unaudited, never locks roles."""

from fractions import Fraction

import pytest
from sqlalchemy import create_engine, text

from app.api.endpoints import units as units_endpoint
from tests.factories.catalogue_units import add_rate_output, create_unit, unit_state
from tests.factories.platform_admins import commit_platform_admin
from tests.platform_route_support import (
    BUSY,
    budget_spent_at_commit,
    refusal,
)

pytestmark = pytest.mark.integration

_EDIT = {"conversion_factor": "1/100"}


@pytest.fixture
def unit(requires_postgres):
    root = create_unit("lock-g")
    return create_unit("lock-mg", base=root, factor=Fraction(1, 1000))


@pytest.fixture
def owner(guarded_database):
    engine = create_engine(guarded_database.migration_database_url)
    yield engine
    engine.dispose()


def _put(client, unit):
    return client.put(f"/api/units/{unit}", json=_EDIT)


def _assert_busy_and_unchanged(response, unit, before):
    assert refusal(response) == BUSY
    assert response.headers["Retry-After"] == "1"
    assert unit_state(unit) == before


@pytest.mark.parametrize("moment", ["validation", "statement", "commit"])
def test_unit_update_past_the_budget_is_busy_and_commits_nothing(
    unit, api_client, monkeypatch, moment
):
    client = api_client(principal=commit_platform_admin("Platform Admin"))
    add_rate_output(create_unit("lock-per-h"))
    before = unit_state(unit)

    with pytest.MonkeyPatch.context() as patch:
        if moment == "validation":
            patch.setattr("app.services.scientific_rate_units.monotonic", lambda: float("inf"))
            response = _put(client, unit)
        elif moment == "statement":
            patch.setenv("COMMAND_STATEMENT_TIMEOUT_MS", "300")
            load_rate_units = units_endpoint.load_rate_units

            def slow_load(db):
                db.execute(text("SELECT pg_sleep(1)"))
                return load_rate_units(db)

            patch.setattr(units_endpoint, "load_rate_units", slow_load)
            response = _put(client, unit)
        else:
            with budget_spent_at_commit():
                response = _put(client, unit)

    _assert_busy_and_unchanged(response, unit, before)
    retry = _put(client, unit)
    assert retry.status_code == 200, retry.text


@pytest.mark.parametrize(
    "held",
    [
        "LOCK TABLE units IN SHARE ROW EXCLUSIVE MODE",
        "LOCK TABLE units IN ROW EXCLUSIVE MODE",
        "LOCK TABLE scientific_rate_units IN ROW EXCLUSIVE MODE",
        "SELECT revision FROM scientific_catalog_epoch WHERE id = 1 FOR SHARE",
    ],
    ids=["units_table", "unit_writer", "rate_relation_writer", "catalogue_epoch"],
)
def test_unit_update_waiting_past_the_lock_timeout_is_busy_and_commits_nothing(
    unit, api_client, owner, monkeypatch, held
):
    monkeypatch.setenv("COMMAND_LOCK_TIMEOUT_MS", "300")
    client = api_client(principal=commit_platform_admin("Platform Admin"))
    before = unit_state(unit)

    with owner.connect() as blocker:
        blocker.execute(text(held))
        response = _put(client, unit)
        blocker.rollback()

    _assert_busy_and_unchanged(response, unit, before)


def test_unit_update_never_commits_without_its_audit_row(unit, api_client, owner, monkeypatch):
    monkeypatch.setenv("COMMAND_LOCK_TIMEOUT_MS", "300")
    monkeypatch.setenv("AUDIT_STRICT", "false")
    client = api_client(principal=commit_platform_admin("Platform Admin"))
    before = unit_state(unit)

    with owner.connect() as blocker:
        blocker.execute(text("LOCK TABLE audit_logs IN SHARE MODE"))
        response = _put(client, unit)
        blocker.rollback()

    _assert_busy_and_unchanged(response, unit, before)


def test_unit_update_never_locks_the_roles_row(unit, api_client, owner, monkeypatch):
    monkeypatch.setenv("COMMAND_LOCK_TIMEOUT_MS", "300")
    admin = commit_platform_admin("Platform Admin", human=True)
    client = api_client(principal=admin)
    hold_role = text("SELECT id FROM roles WHERE name = 'admin' FOR UPDATE")

    with owner.connect() as blocker:
        blocker.execute(hold_role)
        unblocked = _put(client, unit)
        blocker.rollback()
    assert unblocked.status_code == 200, unblocked.text

    before = unit_state(unit)
    with owner.connect() as blocker:
        blocker.execute(hold_role)
        blocker.execute(text("SELECT id FROM users WHERE id = :id FOR UPDATE"), {"id": admin.id})
        deactivating = client.put(f"/api/units/{unit}", json={"conversion_factor": "1/10"})
        blocker.rollback()
    _assert_busy_and_unchanged(deactivating, unit, before)
