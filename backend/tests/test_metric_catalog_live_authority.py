"""Metric catalog writes re-check live platform authority, hold it to commit and stay bounded (#1360)."""

import pytest
from sqlalchemy import create_engine, select, text

from app.api.endpoints import metrics as metrics_endpoint
from app.core.authorization import require_platform_admin
from app.models.domain import MeasurementType
from app.services.command_receipts import advisory_lock_key
from tests.factories.catalogue_metrics import catalog_state, create_metric
from tests.factories.platform_admins import commit_platform_admin
from tests.factories.users import commit_session
from tests.platform_route_support import (
    ADMIN_REQUIRED,
    BUSY,
    REVOKED,
    Race,
    admit_then_revoke,
    before_call,
    budget_spent_at_commit,
    refusal,
    revocation,
)

pytestmark = [pytest.mark.integration, pytest.mark.core]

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


@pytest.mark.parametrize("write", list(_WRITES))
@pytest.mark.parametrize(
    "human, kind, expected",
    [
        (False, "grant_removed", ADMIN_REQUIRED),
        (False, "deactivated", REVOKED),
        (False, "key_rotated", REVOKED),
        (True, "session_revoked", REVOKED),
    ],
    ids=[
        "service-grant_removed",
        "service-deactivated",
        "service-key_rotated",
        "human-session_revoked",
    ],
)
def test_metric_write_is_refused_when_platform_admin_is_revoked_before_commit(
    metric, api_client, write, human, kind, expected
):
    admin = commit_platform_admin("Catalog Admin", human=human)
    client = api_client(
        principal=admin, overrides={require_platform_admin: admit_then_revoke(kind)}
    )
    before = catalog_state()

    response = _send(client, write, metric)

    assert refusal(response) == expected
    assert catalog_state() == before


@pytest.mark.parametrize(
    "kind",
    ["deactivated", "session_revoked", "grant_removed"],
    ids=["identity", "session", "grant"],
)
def test_metric_write_holds_live_authority_until_commit(metric, api_client, monkeypatch, kind):
    admin = commit_platform_admin("Catalog Admin", human=True)
    race = Race(
        revocation(kind, admin),
        lambda db: db.scalar(
            select(MeasurementType.description).where(MeasurementType.id == metric)
        ),
    )
    before_call(monkeypatch, metrics_endpoint, "log_event", race.start_and_wait_blocked)

    response = _send(api_client(principal=admin), "update", metric)
    race.join()

    assert response.status_code == 200, response.text
    assert race.observed == "Edited"


def test_metric_write_refused_by_a_signed_out_session_then_retried_changes_once(metric, api_client):
    admin = commit_platform_admin("Catalog Admin", human=True)
    before = catalog_state()

    signed_out = _send(
        api_client(
            principal=admin,
            overrides={require_platform_admin: admit_then_revoke("session_revoked")},
        ),
        "update",
        metric,
    )
    assert refusal(signed_out) == REVOKED
    assert catalog_state() == before

    signed_in = admin.model_copy(update={"session_id": commit_session(admin.id)})
    retried = _send(
        api_client(principal=signed_in, overrides={require_platform_admin: require_platform_admin}),
        "update",
        metric,
    )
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
