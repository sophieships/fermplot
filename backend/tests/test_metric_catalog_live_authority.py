"""Metric catalog writes require platform admission and stay bounded."""

import pytest
from sqlalchemy import create_engine, text

from app.services.command_receipts import advisory_lock_key
from tests.factories.catalogue_metrics import catalog_state, create_metric
from tests.factories.platform_admins import commit_platform_admin
from tests.factories.users import commit_session, session_authorization
from tests.platform_route_support import (
    BUSY,
    budget_spent_at_commit,
    refusal,
)

pytestmark = pytest.mark.integration

_RULES = [{"rule": "warmup", "params": {"duration_hours": 0.5}, "severity": "info"}]
_WRITES = {
    "create": ("POST", "/api/metrics", {"display_name": "Live New"}),
    "update": ("PUT", "/api/metrics/live_metric", {"description": "Edited"}),
    "delete": ("DELETE", "/api/metrics/live_metric", None),
    "review": ("POST", "/api/metrics/live_metric/review", None),
    "quality_rules": ("PUT", "/api/metric-types/{metric}/quality-rules", {"quality_rules": _RULES}),
}


@pytest.fixture
def metric(requires_postgres):
    return create_metric("live_metric", is_reviewed=False)


@pytest.fixture
def owner(guarded_database):
    engine = create_engine(guarded_database.migration_database_url)
    yield engine
    engine.dispose()


def _send(client, write: str, metric):
    method, path, payload = _WRITES[write]
    return client.request(method, path.format(metric=metric), json=payload)


def test_metric_write_refused_by_a_signed_out_session_then_retried_changes_once(
    metric, api_client, jwt_session_mode
):
    admin = commit_platform_admin("Catalog Admin")
    before = catalog_state()
    client = api_client()
    session_id = commit_session(admin.id, revoked_reason="logout")
    client.headers["Authorization"] = session_authorization(admin.id, session_id=session_id)

    signed_out = _send(client, "update", metric)

    assert signed_out.status_code == 401
    assert signed_out.json() == {"detail": "Invalid session token"}
    assert catalog_state() == before

    client.headers["Authorization"] = session_authorization(admin.id)
    retried = _send(client, "update", metric)
    assert retried.status_code == 200, retried.text
    after = catalog_state()
    assert [revision.version for revision in after.revisions] == [1]
    assert [row.action for row in after.audit] == ["update"]


@pytest.mark.parametrize(
    "write, held",
    [
        ("update", f"SELECT pg_advisory_xact_lock({advisory_lock_key('metric_catalog')})"),
        ("update", "SELECT id FROM measurement_types WHERE code = 'live_metric' FOR UPDATE"),
        ("create", "SELECT revision FROM scientific_catalog_epoch WHERE id = 1 FOR SHARE"),
        ("delete", "LOCK TABLE audit_logs IN SHARE MODE"),
        ("review", "LOCK TABLE metric_hierarchies IN ACCESS EXCLUSIVE MODE"),
    ],
    ids=["catalog_lock", "metric_row", "catalogue_epoch", "audit_append", "hierarchy_read"],
)
def test_metric_write_waiting_past_the_lock_timeout_is_busy_and_commits_nothing(
    metric, api_client, owner, monkeypatch, write, held
):
    monkeypatch.setenv("COMMAND_LOCK_TIMEOUT_MS", "300")
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUDIT_STRICT", "false")
    client = api_client(principal=commit_platform_admin("Catalog Admin"))
    before = catalog_state()

    with owner.connect() as blocker:
        blocker.execute(text(held))
        response = _send(client, write, metric)
        blocker.rollback()

    assert refusal(response) == BUSY
    assert response.headers["Retry-After"] == "1"
    assert catalog_state() == before
    assert _send(client, write, metric).status_code < 300


def test_metric_write_past_the_total_budget_is_busy_and_commits_nothing(metric, api_client):
    client = api_client(principal=commit_platform_admin("Catalog Admin"))
    before = catalog_state()

    with budget_spent_at_commit():
        response = _send(client, "update", metric)

    assert refusal(response) == BUSY
    assert catalog_state() == before
