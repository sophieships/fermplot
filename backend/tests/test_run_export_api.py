"""Tests for the run export bundle endpoint."""

import io
import json
import zipfile
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.api.endpoints import runs
from app.api.endpoints.runs import _PreparedBundleResponse
from app.models.domain import Run
from tests.db_doubles import FakeQuery
from tests.run_export_fixtures import FakeExportDB, _channel, use_channel_doubles


@pytest.fixture(autouse=True)
def _catalog_fingerprint(monkeypatch, request):
    """Keep endpoint tests focused on bundle transmission."""
    for module in (
        "app.services.run_export",
        "app.services.series_queries",
    ):
        monkeypatch.setattr(f"{module}.scientific_catalog_fingerprint", lambda db: "a" * 64)
    monkeypatch.setattr("app.services.run_detail.run_data_catalog_fingerprint", lambda db: "a" * 64)
    if request.node.get_closest_marker("integration") is None:
        monkeypatch.setattr("app.services.run_export.unit_evidence_fingerprints", lambda db: {})
    use_channel_doubles(monkeypatch)
    monkeypatch.setattr(
        "app.api.endpoints.runs.scientific_read_session", lambda db: nullcontext(db)
    )


NOW = datetime(2026, 8, 16, 9, 0, tzinfo=timezone.utc)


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
            return FakeQuery([self._run] if self._run is not None else [])
        return super().query(*entities)


def _run():
    return SimpleNamespace(
        id=uuid4(),
        workspace_id=uuid4(),
        vessel_id=None,
        name="Fed-batch #7",
        description=None,
        status="completed",
        data_revision=0,
        timezone="UTC",
        origin_ts_utc=NOW,
        origin_kind="declared",
        run_start_ts_utc=NOW,
        run_end_ts_utc=None,
        duration_hours=None,
        organism=None,
        strain=None,
        operation_mode=None,
        operation_mode_origin=None,
        run_metadata=None,
        experiment_id=None,
        ph_calibration_buffers=None,
        created_at=NOW,
        updated_at=NOW,
    )


def _get(api_client, principal_factory, db, path, actor=None):
    actor = actor or principal_factory("viewer")
    return api_client(principal=actor, authorization=actor, db=db, scientific_db=db).get(path)


def _archive(response):
    return zipfile.ZipFile(io.BytesIO(response.content))


def test_export_streams_a_zip_bundle_with_attachment_name(principal_factory, api_client):
    run = _run()
    db = FakeExportRequestDB(
        run,
        channels=[_channel([0.0], [0.1])],
        metric_versions=[("od600", 1)],
    )

    response = _get(
        api_client, principal_factory, db, f"/api/runs/{run.id}/export?include=timeseries,metadata"
    )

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


def test_exported_run_payload_carries_the_origin_the_detail_route_reports(
    monkeypatch, principal_factory, api_client
):
    monkeypatch.setattr("app.api.endpoints.runs.run_data_catalog_fingerprint", lambda db: "a" * 64)
    run = _run()
    db = FakeExportRequestDB(run, curation_actions=[])

    exported = json.loads(
        _archive(
            _get(api_client, principal_factory, db, f"/api/runs/{run.id}/export?include=metadata")
        ).read("run.json")
    )
    detail = _get(api_client, principal_factory, db, f"/api/runs/{run.id}").json()

    assert detail["origin_kind"] == "declared"
    assert detail["origin_ts_utc"] is not None
    assert exported["origin_kind"] == detail["origin_kind"]
    assert exported["origin_ts_utc"] == detail["origin_ts_utc"]
    assert exported == detail


def test_export_omits_audit_for_a_scientist_and_includes_it_for_an_admin(
    principal_factory, api_client
):
    run = _run()
    db = FakeExportRequestDB(run, audit_logs=[])

    scientist = _archive(
        _get(
            api_client,
            principal_factory,
            db,
            f"/api/runs/{run.id}/export?include=audit",
            principal_factory("scientist"),
        )
    )
    admin = _archive(
        _get(
            api_client,
            principal_factory,
            db,
            f"/api/runs/{run.id}/export?include=audit",
            principal_factory("admin"),
        )
    )

    assert scientist.namelist() == ["manifest.json"]
    assert set(admin.namelist()) == {"manifest.json", "audit.jsonl"}


@pytest.mark.parametrize("include", ["everything", "timeseries,everything", ""])
def test_export_rejects_unknown_include_components(include, principal_factory, api_client):
    run = _run()
    db = FakeExportRequestDB(run)

    response = _get(
        api_client, principal_factory, db, f"/api/runs/{run.id}/export?include={include}"
    )

    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["code"] == "invalid_export_components"
    assert "unknown export components" in detail["message"]


def test_export_default_include_carries_the_documented_members(principal_factory, api_client):
    run = _run()
    db = FakeExportRequestDB(
        run,
        channels=[],
        metric_versions=[],
        assays=[],
        events=[],
        phases=[],
        curation_actions=[],
        audit_logs=[],
        data_source_uploads=[],
    )

    response = _get(
        api_client, principal_factory, db, f"/api/runs/{run.id}/export", principal_factory("admin")
    )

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


def test_export_answers_the_generic_404_when_the_scoped_lookup_finds_nothing(
    principal_factory, api_client
):
    db = FakeExportRequestDB(None)

    response = _get(api_client, principal_factory, db, f"/api/runs/{uuid4()}/export")

    assert response.status_code == 404
    assert response.json()["detail"] == {"code": "not_found"}


def test_export_releases_snapshot_before_delivery_and_removes_file(
    monkeypatch, principal_factory, api_client
):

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
    response = _get(
        api_client,
        principal_factory,
        FakeExportRequestDB(run),
        f"/api/runs/{run.id}/export?include=metadata",
    )
    assert response.status_code == 200
    assert state["path"] is not None and not state["path"].exists()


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
