"""Tests for the run export bundle endpoint."""

import io
from contextlib import nullcontext
import json
import zipfile
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.auth import require_auth
from app.core.authorization import get_authorization_context
from app.db.database import get_db
from app.main import app
from app.models.domain import Run
from app.schemas.auth import Principal, WorkspaceAccess
from tests.test_run_export import FakeExportDB, _measurement_row


@pytest.fixture(autouse=True)
def _catalog_fingerprint(monkeypatch):
    """Keep endpoint tests focused on bundle transmission."""
    monkeypatch.setattr(
        "app.services.run_export.scientific_catalog_fingerprint", lambda db: "a" * 64
    )
    monkeypatch.setattr(
        "app.api.endpoints.runs.scientific_read_session", lambda db: nullcontext(db)
    )


NOW = datetime(2026, 8, 16, 9, 0, tzinfo=timezone.utc)


class FakeRunQuery:
    """Chainable run lookup double."""

    def __init__(self, runs):
        self._runs = list(runs)

    def filter(self, *args, **kwargs):
        return self

    def first(self):
        return self._runs[0] if self._runs else None


class FakeExportRequestDB(FakeExportDB):
    """Export DB double that also answers the endpoint's run lookup."""

    def __init__(self, run, **rows):
        super().__init__(**rows)
        self._run = run

    def get_bind(self):
        return self

    def query(self, *entities):
        # Identity, not equality: comparing ORM attributes builds SQL expressions.
        if len(entities) == 1 and entities[0] is Run:
            return FakeRunQuery([self._run] if self._run is not None else [])
        return super().query(*entities)


def _principal(role: str = "viewer") -> Principal:
    return Principal(
        id=uuid4(),
        display_name="tester",
        principal_type="service",
        roles=["admin"],
        active_workspace=WorkspaceAccess(id=uuid4(), slug="lab", name="Lab", role=role),
    )


def _run():
    return SimpleNamespace(
        id=uuid4(),
        workspace_id=uuid4(),
        name="Fed-batch #7",
        description=None,
        status="completed",
        data_revision=0,
        timezone="UTC",
        origin_ts_utc=NOW,
        origin_kind="declared",
        run_start_ts_utc=NOW,
        run_end_ts_utc=None,
        run_metadata=None,
        experiment_id=None,
        created_at=NOW,
        updated_at=NOW,
    )


def _get(db, path, principal=None):
    actor = principal or _principal()
    app.dependency_overrides[require_auth] = lambda: actor
    app.dependency_overrides[get_authorization_context] = lambda: actor
    app.dependency_overrides[get_db] = lambda: db
    try:
        with TestClient(app) as client:
            return client.get(path)
    finally:
        app.dependency_overrides.clear()


def _archive(response):
    return zipfile.ZipFile(io.BytesIO(response.content))


def test_export_streams_a_zip_bundle_with_attachment_name():
    run = _run()
    db = FakeExportRequestDB(
        run,
        measurements=[_measurement_row(0.0, value_numeric=0.1)],
        metric_versions=[("od600", 1)],
    )

    response = _get(db, f"/api/runs/{run.id}/export?include=timeseries,metadata")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert int(response.headers["content-length"]) == len(response.content)
    assert response.headers["content-disposition"] == (
        f'attachment; filename="fed-batch-7-{str(run.id)[:8]}.zip"'
    )
    archive = _archive(response)
    assert set(archive.namelist()) == {
        "manifest.json",
        "run.json",
        "curation_actions.json",
        "timeseries.csv",
    }
    assert json.loads(archive.read("run.json"))["id"] == str(run.id)


def test_export_omits_audit_for_a_scientist_and_includes_it_for_an_admin():
    run = _run()
    db = FakeExportRequestDB(run, audit_logs=[])

    scientist = _archive(
        _get(db, f"/api/runs/{run.id}/export?include=audit", _principal("scientist"))
    )
    admin = _archive(_get(db, f"/api/runs/{run.id}/export?include=audit", _principal("admin")))

    assert scientist.namelist() == ["manifest.json"]
    assert set(admin.namelist()) == {"manifest.json", "audit.jsonl"}


@pytest.mark.parametrize("include", ["everything", "timeseries,everything", ""])
def test_export_rejects_unknown_include_components(include):
    run = _run()
    db = FakeExportRequestDB(run)

    response = _get(db, f"/api/runs/{run.id}/export?include={include}")

    assert response.status_code == 422
    assert "unknown export components" in response.json()["detail"]


def test_export_default_include_carries_the_documented_members():
    run = _run()
    db = FakeExportRequestDB(
        run,
        measurements=[],
        metric_versions=[],
        assays=[],
        events=[],
        phases=[],
        curation_actions=[],
        audit_logs=[],
        data_source_uploads=[],
    )

    response = _get(db, f"/api/runs/{run.id}/export", _principal("admin"))

    assert set(_archive(response).namelist()) == {
        "manifest.json",
        "run.json",
        "curation_actions.json",
        "timeseries.csv",
        "assays.csv",
        "events.csv",
        "phases.csv",
        "audit.jsonl",
    }


def test_export_answers_404_when_the_scoped_lookup_finds_nothing():
    db = FakeExportRequestDB(None)

    response = _get(db, f"/api/runs/{uuid4()}/export")

    assert response.status_code == 404


def test_export_404_uses_the_generic_envelope_under_enforcement(monkeypatch):
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    db = FakeExportRequestDB(None)

    response = _get(db, f"/api/runs/{uuid4()}/export")

    assert response.status_code == 404
    assert response.json()["detail"] == {"code": "not_found"}


def test_export_releases_snapshot_before_delivery_and_removes_file(monkeypatch):
    from contextlib import contextmanager
    from pathlib import Path
    from app.api.endpoints import runs

    state = {"open": False, "path": None}

    @contextmanager
    def snapshot(db):
        state["open"] = True
        try:
            yield db
        finally:
            state["open"] = False

    original_call = runs._PreparedBundleResponse.__call__

    async def send_prepared(response, scope, receive, send):
        assert not state["open"]
        state["path"] = Path(response.path)
        assert state["path"].stat().st_mode & 0o777 == 0o600
        await original_call(response, scope, receive, send)

    monkeypatch.setattr(runs, "scientific_read_session", snapshot)
    monkeypatch.setattr(runs._PreparedBundleResponse, "__call__", send_prepared)
    run = _run()
    response = _get(FakeExportRequestDB(run), f"/api/runs/{run.id}/export?include=metadata")
    assert response.status_code == 200
    assert state["path"] is not None and not state["path"].exists()


@pytest.mark.asyncio
async def test_export_removes_prepared_file_when_delivery_fails(tmp_path):
    from app.api.endpoints.runs import _PreparedBundleResponse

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
