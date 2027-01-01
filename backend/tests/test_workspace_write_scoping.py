"""PostgreSQL acceptance coverage for workspace-owned mutation paths."""

from __future__ import annotations

import io
from datetime import datetime, timedelta, timezone
from typing import ClassVar
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select, update
from sqlalchemy.exc import DBAPIError, ProgrammingError
from sqlalchemy.orm import Session

from app.core.rate_limit import limiter
from app.db.database import SessionLocal
from app.db.seeds.runner import seed_development, seed_metrics
from app.db.seeds.workspaces import (
    COMPANY_HISTORY_ID,
    COMPANY_SCIENTIST_USER_ID,
    DEVELOPMENT_SANDBOX_ID,
    membership_id,
)
from app.main import app
from app.models.domain import (
    AssayResult,
    AuditLog,
    CurationAction,
    DataSource,
    IngestionJob,
    Job,
    MeasurementChannel,
    MeasurementPointOverride,
    MeasurementType,
    MetricMapping,
    ProcessPhase,
    Role,
    Run,
    RunEvent,
    Sample,
    UploadedFile,
    WorkspaceMembership,
)
from app.services.initiating_authority import host_operator
from app.workers.ingestion import IngestionWorker, enqueue_reprocess_job
from tests.unit_resolution_support import keyed

pytestmark = pytest.mark.core

UNKNOWN_COLUMN = "Private Catalyst Signal XYZ"
COLLIDING_COLUMN = "glucose!!!"
COMPANY_HEADERS = {"X-Dev-Persona": "company-scientist"}


def _keyed(headers: dict[str, str] | None = None) -> dict[str, str]:
    return {**(headers or {}), "Idempotency-Key": f"scoping-{uuid4()}"}


@pytest.fixture(autouse=True)
def _disable_rate_limits():
    enabled = limiter.enabled
    limiter.enabled = False
    yield
    limiter.enabled = enabled


class _RetryPipeline:
    """Record worker snapshots while simulating one transient failure."""

    calls: ClassVar[list[dict]] = []
    fail = True

    def __init__(self, db: Session, **kwargs):
        self.db = db

    def reprocess(self, **kwargs):
        self.calls.append(kwargs)
        if self.fail:
            raise RuntimeError("transient retry probe")
        job = kwargs["job"]
        job.status = "completed"
        job.completed_at = datetime.now(timezone.utc)
        self.db.flush()
        return job


def _upload(
    client: TestClient,
    filename: str,
    *,
    headers: dict[str, str] | None = None,
    run_id: str | None = None,
    force_reprocess: bool = False,
):
    data = {"timezone": "UTC"}
    if run_id is not None:
        data["run_id"] = run_id
    if force_reprocess:
        data["force_reprocess"] = "true"
    csv = (
        f"Time (h),Glucose (g/L),{UNKNOWN_COLUMN},{COLLIDING_COLUMN}\n"
        "0,13.0,100,900\n"
        "2,11.5,120,950\n"
    )
    return client.post(
        "/api/upload",
        data=data,
        files={"file": (filename, io.BytesIO(csv.encode()), "text/csv")},
        headers=keyed(headers or {}),
    )


def _seed_catalog(database_url: str) -> int:
    engine = create_engine(database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
            seed_metrics(db)
            return db.query(MeasurementType).count()
    finally:
        engine.dispose()


def _run_next_ingestion() -> IngestionJob:
    with SessionLocal() as db:
        result = IngestionWorker(db, heartbeat_session_factory=None).run_once()
        assert isinstance(result, IngestionJob)
        return result


def _bundle(db: Session, payload: dict) -> dict[str, object]:
    run = db.get(Run, UUID(payload["run_id"]))
    uploaded_file = db.get(UploadedFile, UUID(payload["file_id"]))
    source = db.get(DataSource, UUID(payload["data_source_id"]))
    assert run is not None
    assert uploaded_file is not None
    assert source is not None
    job = (
        db.query(IngestionJob)
        .filter(IngestionJob.data_source_id == source.id)
        .order_by(IngestionJob.created_at.desc())
        .first()
    )
    mappings = db.query(MetricMapping).filter(MetricMapping.data_source_id == source.id).all()
    points = [
        {
            "data_source_id": str(channel.data_source_id),
            "column_name": channel.column_name,
            "row_index": channel.row_index[0],
        }
        for channel in db.query(MeasurementChannel)
        .filter(MeasurementChannel.run_id == run.id)
        .order_by(MeasurementChannel.column_name)
    ]
    return {
        "run": run,
        "file": uploaded_file,
        "source": source,
        "job": job,
        "mappings": mappings,
        "points": points,
    }


@pytest.mark.integration
def test_upload_and_mutation_paths_preserve_workspace_isolation(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    metric_count = _seed_catalog(guarded_database.database_url)

    with TestClient(app) as client:
        sandbox_response = _upload(client, "sandbox-write.csv")
        company_response = _upload(
            client,
            "company-write.csv",
            headers=COMPANY_HEADERS,
        )
        assert sandbox_response.status_code == 202, sandbox_response.text
        assert company_response.status_code == 202, company_response.text
        _run_next_ingestion()
        _run_next_ingestion()

        engine = create_engine(guarded_database.database_url)
        try:
            with Session(engine) as db:
                sandbox = _bundle(db, sandbox_response.json())
                company = _bundle(db, company_response.json())

                for bundle, workspace_id in (
                    (sandbox, DEVELOPMENT_SANDBOX_ID),
                    (company, COMPANY_HISTORY_ID),
                ):
                    assert bundle["run"].workspace_id == workspace_id
                    assert bundle["file"].workspace_id == workspace_id
                    assert bundle["source"].workspace_id == workspace_id
                    assert bundle["job"].step_details["worker"]["workspace_id"] == str(workspace_id)
                    assert bundle["points"]
                    assert set(
                        db.scalars(
                            select(MeasurementChannel.workspace_id).where(
                                MeasurementChannel.run_id == bundle["run"].id
                            )
                        )
                    ) == {workspace_id}

                    for private_column in (UNKNOWN_COLUMN, COLLIDING_COLUMN):
                        unknown_mapping = next(
                            mapping
                            for mapping in bundle["mappings"]
                            if mapping.column_name == private_column
                        )
                        assert unknown_mapping.measurement_type_id is None
                        assert unknown_mapping.resolution_method == "unresolved"
                        channel = (
                            db.query(MeasurementChannel)
                            .filter_by(metric_mapping_id=unknown_mapping.id)
                            .one()
                        )
                        assert channel.workspace_id == workspace_id
                        assert channel.measurement_type_id is None
                        assert channel.column_name == private_column

                assert db.query(MeasurementType).count() == metric_count
                assert (
                    db.query(MeasurementType).filter(MeasurementType.name == UNKNOWN_COLUMN).count()
                    == 0
                )
                assert (
                    len(
                        {
                            next(
                                mapping.id
                                for mapping in bundle["mappings"]
                                if mapping.column_name == UNKNOWN_COLUMN
                            )
                            for bundle in (sandbox, company)
                        }
                    )
                    == 2
                )

                sandbox_point = sandbox["points"][0]
                company_point = company["points"][0]
                company_mapping = company["mappings"][0]
                company_run_id = str(company["run"].id)
                company_run_name = company["run"].name
                company_run_status = company["run"].status
                company_source_id = str(company["source"].id)
                counts_before = {
                    "files": db.query(UploadedFile).count(),
                    "events": db.query(RunEvent).count(),
                    "phases": db.query(ProcessPhase).count(),
                    "samples": db.query(Sample).count(),
                    "assays": db.query(AssayResult).count(),
                    "actions": db.query(CurationAction).count(),
                }

            company_sample_response = client.post(
                f"/api/runs/{company_run_id}/samples",
                headers=_keyed(COMPANY_HEADERS),
                json={"sample_code": "COMPANY-SAMPLE", "sample_time_hours": 1},
            )
            assert company_sample_response.status_code == 201
            company_sample_id = company_sample_response.json()["result"]["id"]

            company_assay_response = client.post(
                f"/api/samples/{company_sample_id}/assay-results",
                headers=_keyed(COMPANY_HEADERS),
                json={
                    "measurement_type_code": "glucose",
                    "unit_symbol": "g/L",
                    "value_numeric": 12.5,
                },
            )
            assert company_assay_response.status_code == 201
            company_assay_id = company_assay_response.json()["result"]["id"]

            hidden_assay = client.post(
                f"/api/samples/{company_sample_id}/assay-results",
                json={
                    "measurement_type_code": "glucose",
                    "unit_symbol": "g/L",
                    "value_numeric": 99,
                },
                headers=_keyed(),
            )
            assert hidden_assay.status_code == 404
            assert hidden_assay.json() == {"detail": {"code": "not_found"}}

            hidden_upload = _upload(
                client,
                "hidden-attach.csv",
                run_id=company_run_id,
            )
            assert hidden_upload.status_code == 404
            assert hidden_upload.json() == {"detail": {"code": "not_found"}}
            unknown_upload = _upload(
                client,
                "unknown-attach.csv",
                run_id=str(UUID(int=999)),
            )
            malformed_upload = _upload(
                client,
                "malformed-attach.csv",
                run_id="not-a-uuid",
            )
            assert unknown_upload.status_code == malformed_upload.status_code == 404
            assert unknown_upload.json() == malformed_upload.json() == hidden_upload.json()

            hidden_writes = (
                client.post(
                    f"/api/runs/{company_run_id}/events",
                    json={"event_type": "feed_start"},
                    headers=_keyed(),
                ),
                client.post(
                    f"/api/runs/{company_run_id}/phases",
                    json={"phase_type": "production", "start_time_hours": 1},
                    headers=_keyed(),
                ),
                client.post(
                    f"/api/runs/{company_run_id}/samples",
                    json={"sample_code": "HIDDEN", "sample_time_hours": 1},
                    headers=_keyed(),
                ),
                client.post(
                    f"/api/samples/{company_sample_id}/corrections",
                    json={"volume_ml": 2, "reason": "Cross-workspace probe"},
                    headers=_keyed(),
                ),
                client.post(
                    f"/api/assay-results/{company_assay_id}/corrections",
                    json={"value_numeric": 2, "reason": "Cross-workspace probe"},
                    headers=_keyed(),
                ),
                client.patch(
                    f"/api/runs/{company_run_id}",
                    json={"name": "Hijacked run name", "change_reason": "correction"},
                    headers=_keyed(),
                ),
                client.patch(
                    f"/api/metric-mappings/{company_mapping.id}",
                    json={"measurement_type_code": "glucose"},
                    headers=_keyed(),
                ),
                client.post(
                    f"/api/metric-mappings/{company_mapping.id}/confirm",
                    json={},
                    headers=_keyed(),
                ),
                client.post(
                    f"/api/ingestions/{company_source_id}/reprocess",
                    json={"change_reason": "recalibration"},
                    headers=_keyed(),
                ),
            )
            for response in hidden_writes:
                assert response.status_code == 404, response.text
                assert response.json() == {"detail": {"code": "not_found"}}

            mixed_curation = client.post(
                "/api/curation/measurements/mark-invalid",
                headers=_keyed(),
                json={
                    "points": [sandbox_point, company_point],
                    "reason": "Cross-workspace probe",
                    "change_reason": "data_curation",
                },
            )
            assert mixed_curation.status_code == 404
            assert mixed_curation.json() == {"detail": {"code": "not_found"}}

            company_action_response = client.post(
                "/api/curation/measurements/mark-suspect",
                headers=_keyed(COMPANY_HEADERS),
                json={
                    "points": [company_point],
                    "reason": "Company review",
                    "change_reason": "data_curation",
                },
            )
            assert company_action_response.status_code == 200
            company_action_id = company_action_response.json()["id"]

            hidden_reverse = client.post(
                f"/api/curation/actions/{company_action_id}/reverse",
                headers=_keyed(),
                json={"reason": "Cross-workspace probe", "change_reason": "data_curation"},
            )
            assert hidden_reverse.status_code == 404
            assert hidden_reverse.json() == {"detail": {"code": "not_found"}}

            with Session(engine) as db:
                assert db.query(UploadedFile).count() == counts_before["files"]
                assert db.query(RunEvent).count() == counts_before["events"]
                assert db.query(ProcessPhase).count() == counts_before["phases"]
                assert db.query(Sample).count() == counts_before["samples"] + 1
                assert db.query(AssayResult).count() == counts_before["assays"] + 1
                assert (
                    db.query(MeasurementPointOverride)
                    .filter(
                        MeasurementPointOverride.data_source_id
                        == UUID(sandbox_point["data_source_id"])
                    )
                    .count()
                    == 0
                )
                assert db.query(CurationAction).count() == counts_before["actions"] + 1
                probed_run = db.get_one(Run, UUID(company_run_id))
                assert probed_run.name == company_run_name
                assert probed_run.status == company_run_status
                company_action = db.get_one(CurationAction, UUID(company_action_id))
                assert company_action.workspace_id == COMPANY_HISTORY_ID
                assert company_action.reversed_by_action_id is None
        finally:
            engine.dispose()


@pytest.mark.integration
def test_run_rename_and_archive_stay_workspace_local(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    _seed_catalog(guarded_database.database_url)

    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            run = Run(
                workspace_id=COMPANY_HISTORY_ID,
                name="Company rename target",
                status="completed",
            )
            db.add(run)
            db.commit()
            run_id = str(run.id)

        company_admin = {
            "X-Dev-Persona": "workspace-administrator",
            "X-Workspace-ID": str(COMPANY_HISTORY_ID),
        }
        sandbox_admin = {
            "X-Dev-Persona": "workspace-administrator",
            "X-Workspace-ID": str(DEVELOPMENT_SANDBOX_ID),
        }

        with TestClient(app) as client:
            hidden_archive = client.delete(
                f"/api/runs/{run_id}",
                params={"change_reason": "cleanup"},
                headers=_keyed(sandbox_admin),
            )
            malformed_archive = client.delete(
                "/api/runs/not-a-uuid",
                params={"change_reason": "cleanup"},
                headers=_keyed(company_admin),
            )
            malformed_patch = client.patch(
                "/api/runs/not-a-uuid",
                headers=_keyed(COMPANY_HEADERS),
                json={"name": "Probe", "change_reason": "correction"},
            )
            for response in (hidden_archive, malformed_archive, malformed_patch):
                assert response.status_code == 404, response.text
                assert response.json() == {"detail": {"code": "not_found"}}

            for body in (
                {},
                {"status": "bogus"},
                {"status": "archived"},
                {"name": "  "},
                {"name": "Renamed", "statuss": "completed"},
            ):
                rejected = client.patch(
                    f"/api/runs/{run_id}",
                    headers=_keyed(COMPANY_HEADERS),
                    json=body,
                )
                assert rejected.status_code == 422, (body, rejected.text)

            renamed = client.patch(
                f"/api/runs/{run_id}",
                headers=_keyed(COMPANY_HEADERS),
                json={
                    "name": "Company rename target v2",
                    "description": "Typo fixed",
                    "change_reason": "correction",
                },
            )
            assert renamed.status_code == 200, renamed.text
            assert renamed.json()["result"]["kind"] == "run"
            renamed_detail = client.get(f"/api/runs/{run_id}", headers=COMPANY_HEADERS).json()
            assert renamed_detail["name"] == "Company rename target v2"
            assert renamed_detail["description"] == "Typo fixed"

            facets_before = client.get("/api/runs/facets", headers=COMPANY_HEADERS)
            assert facets_before.status_code == 200, facets_before.text

            denied = client.delete(
                f"/api/runs/{run_id}",
                params={"change_reason": "cleanup"},
                headers=_keyed(COMPANY_HEADERS),
            )
            assert denied.status_code == 403, denied.text
            assert denied.json()["detail"] == {"code": "workspace_permission_denied"}

            archived = client.delete(
                f"/api/runs/{run_id}",
                params={"change_reason": "cleanup"},
                headers=_keyed(company_admin),
            )
            assert archived.status_code == 200, archived.text
            repeat = client.delete(
                f"/api/runs/{run_id}",
                params={"change_reason": "cleanup"},
                headers=_keyed(company_admin),
            )
            assert repeat.status_code == 200, repeat.text

            listed = client.get("/api/runs", headers=COMPANY_HEADERS)
            assert run_id not in [item["id"] for item in listed.json()["runs"]]

            facets_after = client.get("/api/runs/facets", headers=COMPANY_HEADERS)
            assert facets_after.json()["total"] == facets_before.json()["total"] - 1

            archived_only = client.get(
                "/api/runs?status=archived",
                headers=COMPANY_HEADERS,
            )
            assert run_id in [item["id"] for item in archived_only.json()["runs"]]

            detail = client.get(f"/api/runs/{run_id}", headers=COMPANY_HEADERS)
            assert detail.status_code == 200, detail.text
            assert detail.json()["status"] == "archived"
            archived_data = client.get(
                f"/api/runs/{run_id}/data?series_representation=acquisition-v2",
                headers=COMPANY_HEADERS,
            )
            assert archived_data.status_code == 200, archived_data.text

            noop = client.patch(
                f"/api/runs/{run_id}",
                headers=_keyed(COMPANY_HEADERS),
                json={"name": detail.json()["name"], "change_reason": "correction"},
            )
            assert noop.status_code == 200, noop.text

            restored = client.patch(
                f"/api/runs/{run_id}",
                headers=_keyed(COMPANY_HEADERS),
                json={"status": "draft", "change_reason": "correction"},
            )
            assert restored.status_code == 200, restored.text
            restored_detail = client.get(f"/api/runs/{run_id}", headers=COMPANY_HEADERS)
            assert restored_detail.json()["status"] == "draft"

        with Session(engine) as db:
            stored = db.get(Run, UUID(run_id))
            assert stored is not None
            assert stored.workspace_id == COMPANY_HISTORY_ID
            assert stored.name == "Company rename target v2"
            assert stored.status == "draft"

            audit_rows = (
                db.query(AuditLog)
                .filter(
                    AuditLog.target_type == "run",
                    AuditLog.target_id == run_id,
                )
                .order_by(AuditLog.id)
                .all()
            )
            assert [row.action for row in audit_rows] == ["update", "delete", "update"]
            assert {row.workspace_id for row in audit_rows} == {COMPANY_HISTORY_ID}
            assert audit_rows[0].before_json["name"] == "Company rename target"
            assert audit_rows[0].after_json["name"] == "Company rename target v2"
            assert audit_rows[1].before_json["status"] == "completed"
            assert audit_rows[1].after_json["status"] == "archived"
            assert audit_rows[2].after_json["status"] == "draft"
    finally:
        engine.dispose()


@pytest.mark.integration
@pytest.mark.parametrize("role", ["viewer", "technician"])
def test_curation_write_below_scientist_is_refused(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
    role: str,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    _seed_catalog(guarded_database.database_url)

    with TestClient(app) as client:
        uploaded = _upload(client, "company-curation.csv", headers=COMPANY_HEADERS)
        assert uploaded.status_code == 202, uploaded.text
        _run_next_ingestion()

        engine = create_engine(guarded_database.database_url)
        try:
            with Session(engine) as db:
                point = _bundle(db, uploaded.json())["points"][0]
                membership = db.get_one(
                    WorkspaceMembership,
                    membership_id(COMPANY_SCIENTIST_USER_ID, COMPANY_HISTORY_ID),
                )
                membership.role_id = db.query(Role.id).filter_by(name=role).scalar()
                db.commit()
                actions_before = db.query(CurationAction).count()

            refused = client.post(
                "/api/curation/measurements/mark-suspect",
                headers=_keyed(COMPANY_HEADERS),
                json={"points": [point], "reason": "Review", "change_reason": "data_curation"},
            )
            assert refused.status_code == 403, refused.text
            assert refused.json()["detail"] == {"code": "workspace_permission_denied"}

            with Session(engine) as db:
                assert db.query(MeasurementPointOverride).count() == 0
                assert db.query(CurationAction).count() == actions_before
        finally:
            engine.dispose()


@pytest.mark.integration
def test_database_rejects_workspace_snapshot_drift_before_worker_retry(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    _seed_catalog(guarded_database.database_url)

    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            run = Run(
                workspace_id=COMPANY_HISTORY_ID,
                name="Snapshot company run",
                status="completed",
            )
            db.add(run)
            db.flush()
            source = DataSource(
                workspace_id=COMPANY_HISTORY_ID,
                run_id=run.id,
                source_type="api_import",
                source_name="snapshot-source",
            )
            db.add(source)
            db.flush()
            job = IngestionJob(
                data_source_id=source.id,
                status="pending",
                current_step="queued",
                actor="snapshot-test",
                step_details={
                    "worker": {
                        "kind": "reprocess",
                        "workspace_id": str(DEVELOPMENT_SANDBOX_ID),
                    }
                },
            )
            db.add(job)
            with pytest.raises(DBAPIError) as exc_info:
                db.flush()
            assert exc_info.value.orig.sqlstate == "P0001"
    finally:
        engine.dispose()


@pytest.mark.integration
def test_claim_and_retry_reuse_the_queued_workspace_snapshot(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    _seed_catalog(guarded_database.database_url)
    _RetryPipeline.calls = []
    _RetryPipeline.fail = True

    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            run = Run(
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                name="Claim snapshot run",
                status="completed",
            )
            db.add(run)
            db.flush()
            source = DataSource(
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                run_id=run.id,
                source_type="api_import",
                source_name="claim-snapshot-source",
            )
            db.add(source)
            db.flush()
            job = enqueue_reprocess_job(
                db,
                host_operator("snapshot-test", DEVELOPMENT_SANDBOX_ID),
                data_source_id=str(source.id),
                actor="snapshot-test",
            )
            db.commit()

            job_id = job.id
            worker = IngestionWorker(db, pipeline_cls=_RetryPipeline)
            with pytest.raises(RuntimeError, match="transient retry probe"):
                worker.run_once()
            db.expire_all()
            requeued = db.get(IngestionJob, job_id)
            assert requeued is not None
            assert requeued.status == "pending"
            assert requeued.failure_kind == "transient"
            assert requeued.job_attempt == 1
            assert _RetryPipeline.calls[0]["workspace_id"] == str(DEVELOPMENT_SANDBOX_ID)

            _RetryPipeline.fail = False
            db.execute(
                update(Job)
                .where(Job.id == job_id)
                .values(run_after=func.now() - timedelta(minutes=1))
            )
            db.commit()
            completed = worker.run_once()
            assert completed is not None and completed.id == job_id
            db.expire_all()
            requeued = db.get_one(IngestionJob, job_id)
            assert requeued.status == "completed"
            assert requeued.job_attempt == 2
            assert _RetryPipeline.calls[1]["workspace_id"] == str(DEVELOPMENT_SANDBOX_ID)
            assert requeued.step_details is not None
            assert requeued.step_details["worker"]["workspace_id"] == str(DEVELOPMENT_SANDBOX_ID)
            changed_details = dict(requeued.step_details)
            changed_worker = dict(changed_details["worker"])
            changed_worker["workspace_id"] = str(COMPANY_HISTORY_ID)
            changed_details["worker"] = changed_worker
            requeued.step_details = changed_details
            with pytest.raises(ProgrammingError, match="workspace snapshot is immutable"):
                db.flush()
    finally:
        engine.dispose()


@pytest.mark.integration
def test_owned_upload_reprocesses_from_its_durable_path(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    _seed_catalog(guarded_database.database_url)

    with TestClient(app) as client:
        upload_response = _upload(client, "durable-reprocess.csv")
        assert upload_response.status_code == 202, upload_response.text
        payload = upload_response.json()
        _run_next_ingestion()

        response = client.post(
            f"/api/ingestions/{payload['data_source_id']}/reprocess",
            json={"change_reason": "recalibration"},
            headers=_keyed(),
        )
        assert response.status_code == 202, response.text
        _run_next_ingestion()
        detail = client.get(f"/api/ingestions/{response.json()['id']}")
        assert detail.status_code == 200, detail.text
        assert detail.json()["status"] == "completed"

    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            uploaded_file = db.get_one(UploadedFile, UUID(payload["file_id"]))
            assert uploaded_file.workspace_id == DEVELOPMENT_SANDBOX_ID
            assert uploaded_file.file_path.endswith("/durable-reprocess.csv")
            channels = (
                db.query(MeasurementChannel)
                .filter(MeasurementChannel.run_id == UUID(payload["run_id"]))
                .all()
            )
            assert channels
            assert {row.workspace_id for row in channels} == {DEVELOPMENT_SANDBOX_ID}
    finally:
        engine.dispose()
