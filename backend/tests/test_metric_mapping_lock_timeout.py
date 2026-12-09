"""A mapping edit waits on its own row only, and a bounded wait answers command_busy."""

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db.database import SessionLocal
from app.models.domain import AuditLog, CommandReceipt, MetricMapping
from tests.unit_resolution_support import keyed, prepare_ingest_env, seed_mapping

pytestmark = pytest.mark.integration


@pytest.fixture
def headers(requires_postgres, monkeypatch, tmp_path):
    monkeypatch.setenv("COMMAND_LOCK_TIMEOUT_MS", "200")
    return {"Authorization": prepare_ingest_env(monkeypatch, tmp_path)}


def _hold(table: str, row_id) -> Session:
    blocker = SessionLocal()
    blocker.execute(text(f"SELECT 1 FROM {table} WHERE id = :id FOR UPDATE"), {"id": row_id})
    return blocker


def _patch(client, headers, mapping_id):
    return client.patch(
        f"/api/metric-mappings/{mapping_id}",
        json={"measurement_type_code": "glucose"},
        headers=keyed(headers),
    )


def test_mapping_write_waiting_past_the_lock_timeout_is_busy_and_commits_nothing(client, headers):
    mapping_id = seed_mapping()
    blocker = _hold("metric_mappings", mapping_id)
    try:
        response = _patch(client, headers, mapping_id)
    finally:
        blocker.rollback()
        blocker.close()

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "command_busy"
    assert response.headers["Retry-After"] == "1"
    with SessionLocal() as db:
        assert db.get_one(MetricMapping, mapping_id).resolution_method == "fuzzy"
        assert db.query(AuditLog).filter(AuditLog.target_id == str(mapping_id)).count() == 0
        assert db.query(CommandReceipt).count() == 0


def test_mapping_update_does_not_lock_its_data_source(client, headers):
    mapping_id = seed_mapping()
    with SessionLocal() as db:
        data_source_id = db.get_one(MetricMapping, mapping_id).data_source_id
    blocker = _hold("data_sources", data_source_id)
    try:
        response = _patch(client, headers, mapping_id)
    finally:
        blocker.rollback()
        blocker.close()

    assert response.status_code == 200, response.text
    assert response.json()["current_metric"]["code"] == "glucose"
