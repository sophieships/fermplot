"""Tests for the run export bundle's prepared file lifetime."""

from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import pytest

from app.api.endpoints import run_export
from app.api.endpoints.run_export import _PreparedBundleResponse
from app.db.database import SessionLocal
from app.models.domain import AuditAction, AuditLog, TargetType
from tests.unit_resolution_support import INGEST_WORKSPACE_ID, create_run
from tests.unit_resolution_support import ingest_auth as ingest_auth


@pytest.mark.integration
def test_export_releases_snapshot_before_delivery_and_removes_file(
    monkeypatch, client, ingest_auth
):
    snapshot_open = False
    prepared_path: Path | None = None
    scientific_read_session = run_export.scientific_read_session

    @contextmanager
    def snapshot(bind):
        nonlocal snapshot_open
        with scientific_read_session(bind) as db:
            snapshot_open = True
            yield db
        snapshot_open = False

    original_call = run_export._PreparedBundleResponse.__call__

    async def send_prepared(response, scope, receive, send):
        nonlocal prepared_path
        assert not snapshot_open
        prepared_path = Path(response.path)
        assert prepared_path.stat().st_mode & 0o777 == 0o600
        await original_call(response, scope, receive, send)

    monkeypatch.setattr(run_export, "scientific_read_session", snapshot)
    monkeypatch.setattr(run_export._PreparedBundleResponse, "__call__", send_prepared)
    run_id = create_run("Export snapshot")
    response = client.get(
        f"/api/runs/{run_id}/export?include=metadata", headers={"Authorization": ingest_auth}
    )
    assert response.status_code == 200, response.text
    assert prepared_path is not None and not prepared_path.exists()

    with SessionLocal() as db:
        audit_row = (
            db.query(AuditLog)
            .filter(
                AuditLog.action == AuditAction.EXPORT,
                AuditLog.target_type == TargetType.RUN.value,
                AuditLog.target_id == run_id,
            )
            .one()
        )
    assert audit_row.workspace_id == INGEST_WORKSPACE_ID
    assert audit_row.principal_id is not None
    assert audit_row.after_json is not None
    assert audit_row.after_json["components"] == ["metadata"]
    assert audit_row.after_json["filename"].endswith(".zip")

    missing_id = str(uuid4())
    missing = client.get(
        f"/api/runs/{missing_id}/export?include=metadata", headers={"Authorization": ingest_auth}
    )
    assert missing.status_code == 404
    with SessionLocal() as db:
        assert (
            db.query(AuditLog)
            .filter(
                AuditLog.action == AuditAction.EXPORT,
                AuditLog.target_id == missing_id,
            )
            .count()
            == 0
        )


@pytest.mark.asyncio
async def test_export_removes_prepared_file_when_delivery_fails(tmp_path):
    path = tmp_path / "prepared.zip"
    path.write_bytes(b"prepared artifact")
    response = _PreparedBundleResponse(path)

    async def disconnected_send(message):
        raise ConnectionError("Client disconnected before response headers")

    async def receive():
        return {"type": "http.disconnect"}

    with pytest.raises(ConnectionError, match="Client disconnected"):
        await response(
            {"type": "http", "method": "GET", "headers": [], "extensions": {}},
            receive,
            disconnected_send,
        )
    assert not path.exists()
