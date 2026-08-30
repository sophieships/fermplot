"""PostgreSQL acceptance coverage for workspace-owned mutation paths."""

from __future__ import annotations

import io
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.exc import DBAPIError, ProgrammingError
from sqlalchemy.orm import Session

from app.db.database import SessionLocal
from app.db.seeds.runner import seed_development, seed_metrics
from app.db.seeds.workspaces import (
    COMPANY_HISTORY_ID,
    DEVELOPMENT_SANDBOX_ID,
)
from app.core.rate_limit import limiter
from app.main import app
from app.models.domain import (
    AssayResult,
    AuditLog,
    CurationAction,
    DataSource,
    IngestionJob,
    Measurement,
    MeasurementNormalized,
    MeasurementType,
    MetricMapping,
    ProcessPhase,
    Run,
    RunEvent,
    Sample,
    UploadedFile,
)
from app.services.ingestion_pipeline import IngestionPipeline
from app.workers.ingestion import IngestionWorker

UNKNOWN_COLUMN = "Private Catalyst Signal XYZ"
COLLIDING_COLUMN = "glucose!!!"
COMPANY_HEADERS = {"X-Dev-Persona": "company-scientist"}


@pytest.fixture(autouse=True)
def _disable_rate_limits():
    enabled = limiter.enabled
    limiter.enabled = False
    yield
    limiter.enabled = enabled


class _RetryPipeline:
    """Record worker snapshots while simulating one transient failure."""

    calls: list[dict] = []
    fail = True

    def __init__(self, db: Session):
        self.db = db

    def reprocess(self, **kwargs):
        self.calls.append(kwargs)
        if self.fail:
            raise RuntimeError("transient retry probe")
        job = kwargs["job"]
        job.status = "completed"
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
        headers=headers,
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
    mappings = (
        db.query(MetricMapping)
        .filter(MetricMapping.data_source_id == source.id)
        .all()
    )
    measurements = (
        db.query(Measurement)
        .filter(Measurement.run_id == run.id)
        .order_by(Measurement.id)
        .all()
    )
    return {
        "run": run,
        "file": uploaded_file,
        "source": source,
        "job": job,
        "mappings": mappings,
        "measurements": measurements,
    }


@pytest.mark.acceptance
@pytest.mark.integration
def test_upload_and_mutation_paths_preserve_workspace_isolation(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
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
                    assert bundle["job"].step_details["worker"]["workspace_id"] == str(
                        workspace_id
                    )
                    assert bundle["measurements"]
                    assert {
                        measurement.workspace_id
                        for measurement in bundle["measurements"]
                    } == {workspace_id}

                    for private_column in (UNKNOWN_COLUMN, COLLIDING_COLUMN):
                        unknown_mapping = next(
                            mapping
                            for mapping in bundle["mappings"]
                            if mapping.column_name == private_column
                        )
                        assert unknown_mapping.measurement_type_id is None
                        assert unknown_mapping.resolution_method == "unresolved"
                        assert (
                            db.query(MeasurementNormalized)
                            .filter(
                                MeasurementNormalized.metric_mapping_id
                                == unknown_mapping.id
                            )
                            .count()
                            == 0
                        )

                assert db.query(MeasurementType).count() == metric_count
                assert (
                    db.query(MeasurementType)
                    .filter(MeasurementType.name == UNKNOWN_COLUMN)
                    .count()
                    == 0
                )
                assert len(
                    {
                        next(
                            mapping.id
                            for mapping in bundle["mappings"]
                            if mapping.column_name == UNKNOWN_COLUMN
                        )
                        for bundle in (sandbox, company)
                    }
                ) == 2

                sandbox_measurement = sandbox["measurements"][0]
                company_measurement = company["measurements"][0]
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
                headers=COMPANY_HEADERS,
                json={"sample_code": "COMPANY-SAMPLE", "sample_time_hours": 1},
            )
            assert company_sample_response.status_code == 201
            company_sample_id = company_sample_response.json()["id"]

            company_assay_response = client.post(
                f"/api/samples/{company_sample_id}/assay-results",
                headers=COMPANY_HEADERS,
                json={
                    "measurement_type_code": "glucose",
                    "unit_symbol": "g/L",
                    "value_numeric": 12.5,
                },
            )
            assert company_assay_response.status_code == 201

            hidden_assay = client.post(
                f"/api/samples/{company_sample_id}/assay-results",
                json={
                    "measurement_type_code": "glucose",
                    "unit_symbol": "g/L",
                    "value_numeric": 99,
                },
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
            assert (
                unknown_upload.json()
                == malformed_upload.json()
                == hidden_upload.json()
            )

            hidden_writes = (
                client.post(
                    f"/api/runs/{company_run_id}/events",
                    json={"event_type": "feed_start"},
                ),
                client.post(
                    f"/api/runs/{company_run_id}/phases",
                    json={"phase_type": "production", "start_time_hours": 1},
                ),
                client.post(
                    f"/api/runs/{company_run_id}/samples",
                    json={"sample_code": "HIDDEN", "sample_time_hours": 1},
                ),
                client.patch(
                    f"/api/runs/{company_run_id}",
                    json={"name": "Hijacked run name"},
                ),
                client.patch(
                    f"/api/metric-mappings/{company_mapping.id}",
                    json={"measurement_type_code": "glucose"},
                ),
                client.post(
                    f"/api/metric-mappings/{company_mapping.id}/confirm",
                    json={},
                ),
                client.post(
                    f"/api/ingestions/{company_source_id}/reprocess",
                ),
            )
            for response in hidden_writes:
                assert response.status_code == 404, response.text
                assert response.json() == {"detail": {"code": "not_found"}}

            mixed_curation = client.post(
                "/api/curation/measurements/mark-invalid",
                json={
                    "measurement_ids": [
                        str(sandbox_measurement.id),
                        str(company_measurement.id),
                    ],
                    "reason": "Cross-workspace probe",
                },
            )
            assert mixed_curation.status_code == 404
            assert mixed_curation.json() == {"detail": {"code": "not_found"}}

            company_action_response = client.post(
                "/api/curation/measurements/mark-suspect",
                headers=COMPANY_HEADERS,
                json={
                    "measurement_ids": [str(company_measurement.id)],
                    "reason": "Company review",
                },
            )
            assert company_action_response.status_code == 200
            company_action_id = company_action_response.json()["id"]

            hidden_reverse = client.post(
                f"/api/curation/actions/{company_action_id}/reverse",
                json={"reason": "Cross-workspace probe"},
            )
            assert hidden_reverse.status_code == 404
            assert hidden_reverse.json() == {"detail": {"code": "not_found"}}

            with Session(engine) as db:
                assert db.query(UploadedFile).count() == counts_before["files"]
                assert db.query(RunEvent).count() == counts_before["events"]
                assert db.query(ProcessPhase).count() == counts_before["phases"]
                assert db.query(Sample).count() == counts_before["samples"] + 1
                assert db.query(AssayResult).count() == counts_before["assays"] + 1
                assert db.get(Measurement, sandbox_measurement.id).quality == "good"
                assert db.query(CurationAction).count() == counts_before["actions"] + 1
                # A write-then-404 would satisfy the counts above, so pin the run
                # fields the hidden PATCH probe tried to change.
                probed_run = db.get(Run, UUID(company_run_id))
                assert probed_run.name == company_run_name
                assert probed_run.status == company_run_status
                company_action = db.get(CurationAction, UUID(company_action_id))
                assert company_action.workspace_id == COMPANY_HISTORY_ID
                assert company_action.reversed_by_action_id is None
        finally:
            engine.dispose()


@pytest.mark.acceptance
@pytest.mark.integration
def test_run_rename_and_archive_stay_workspace_local(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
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
            # An admin whose selected workspace does not own the run learns nothing.
            hidden_archive = client.delete(
                f"/api/runs/{run_id}",
                headers=sandbox_admin,
            )
            malformed_archive = client.delete(
                "/api/runs/not-a-uuid",
                headers=company_admin,
            )
            malformed_patch = client.patch(
                "/api/runs/not-a-uuid",
                headers=COMPANY_HEADERS,
                json={"name": "Probe"},
            )
            # A hidden id and a malformed id must be one indistinguishable 404.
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
                    headers=COMPANY_HEADERS,
                    json=body,
                )
                assert rejected.status_code == 422, (body, rejected.text)

            renamed = client.patch(
                f"/api/runs/{run_id}",
                headers=COMPANY_HEADERS,
                json={
                    "name": "Company rename target v2",
                    "description": "Typo fixed",
                },
            )
            assert renamed.status_code == 200, renamed.text
            assert renamed.json()["name"] == "Company rename target v2"
            assert renamed.json()["description"] == "Typo fixed"

            facets_before = client.get("/api/runs/facets", headers=COMPANY_HEADERS)
            assert facets_before.status_code == 200, facets_before.text

            denied = client.delete(f"/api/runs/{run_id}", headers=COMPANY_HEADERS)
            assert denied.status_code == 403, denied.text
            assert denied.json()["detail"] == {"code": "workspace_permission_denied"}

            archived = client.delete(f"/api/runs/{run_id}", headers=company_admin)
            assert archived.status_code == 204, archived.text
            repeat = client.delete(f"/api/runs/{run_id}", headers=company_admin)
            assert repeat.status_code == 204, repeat.text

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
            archived_data = client.get(f"/api/runs/{run_id}/data", headers=COMPANY_HEADERS)
            assert archived_data.status_code == 200, archived_data.text

            noop = client.patch(
                f"/api/runs/{run_id}",
                headers=COMPANY_HEADERS,
                json={"name": detail.json()["name"]},
            )
            assert noop.status_code == 200, noop.text

            restored = client.patch(
                f"/api/runs/{run_id}",
                headers=COMPANY_HEADERS,
                json={"status": "completed"},
            )
            assert restored.status_code == 200, restored.text
            assert restored.json()["status"] == "completed"

        with Session(engine) as db:
            stored = db.get(Run, UUID(run_id))
            assert stored is not None
            assert stored.workspace_id == COMPANY_HISTORY_ID
            assert stored.name == "Company rename target v2"
            assert stored.status == "completed"

            audit_rows = (
                db.query(AuditLog)
                .filter(
                    AuditLog.target_type == "run",
                    AuditLog.target_id == run_id,
                )
                .order_by(AuditLog.id)
                .all()
            )
            # Rename, archive, restore — in that order. The cross-workspace 404, the
            # malformed ids, the 403 refusal, the idempotent repeat, and the no-op
            # rename all changed nothing and must not appear here.
            assert [row.action for row in audit_rows] == ["update", "delete", "update"]
            assert {row.workspace_id for row in audit_rows} == {COMPANY_HISTORY_ID}
            # prev_hash is null only for the very first row in a fresh chain, so
            # assert the trigger stamped a row_hash on each new row instead.
            assert all(row.row_hash for row in audit_rows)
            assert audit_rows[0].before_json["name"] == "Company rename target"
            assert audit_rows[0].after_json["name"] == "Company rename target v2"
            assert audit_rows[1].before_json["status"] == "completed"
            assert audit_rows[1].after_json["status"] == "archived"
            assert audit_rows[2].after_json["status"] == "completed"
    finally:
        engine.dispose()


@pytest.mark.integration
def test_database_rejects_workspace_snapshot_drift_before_worker_retry(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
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
            with pytest.raises(DBAPIError) as exc_info:
                db.add(job)
                db.flush()
            assert exc_info.value.orig.sqlstate == "P0001"
    finally:
        engine.dispose()


@pytest.mark.acceptance
@pytest.mark.integration
def test_claim_and_retry_reuse_the_queued_workspace_snapshot(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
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
            db.flush()

            worker = IngestionWorker(db, pipeline_cls=_RetryPipeline)
            with pytest.raises(RuntimeError, match="transient retry probe"):
                worker.run_once()
            assert job.status == "pending"
            assert job.failure_kind == "transient"
            assert job.job_attempt == 1
            assert _RetryPipeline.calls[0]["workspace_id"] == str(
                DEVELOPMENT_SANDBOX_ID
            )

            _RetryPipeline.fail = False
            result = worker.run_job(job)
            assert result is job
            assert job.status == "completed"
            assert job.job_attempt == 2
            assert _RetryPipeline.calls[1]["workspace_id"] == str(
                DEVELOPMENT_SANDBOX_ID
            )
            assert job.step_details["worker"]["workspace_id"] == str(
                DEVELOPMENT_SANDBOX_ID
            )
            changed_details = dict(job.step_details)
            changed_worker = dict(changed_details["worker"])
            changed_worker["workspace_id"] = str(COMPANY_HISTORY_ID)
            changed_details["worker"] = changed_worker
            with pytest.raises(
                ProgrammingError,
                match="workspace snapshot is immutable",
            ), db.begin_nested():
                job.step_details = changed_details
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
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    _seed_catalog(guarded_database.database_url)

    with TestClient(app) as client:
        upload_response = _upload(client, "durable-reprocess.csv")
        assert upload_response.status_code == 202, upload_response.text
        payload = upload_response.json()
        _run_next_ingestion()

        response = client.post(
            f"/api/ingestions/{payload['data_source_id']}/reprocess"
        )
        assert response.status_code == 202, response.text
        _run_next_ingestion()
        detail = client.get(f"/api/ingestions/{response.json()['id']}")
        assert detail.status_code == 200, detail.text
        assert detail.json()["status"] == "completed"

    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            uploaded_file = db.get(UploadedFile, UUID(payload["file_id"]))
            assert uploaded_file.workspace_id == DEVELOPMENT_SANDBOX_ID
            assert uploaded_file.file_path.endswith("/durable-reprocess.csv")
            measurements = (
                db.query(Measurement)
                .filter(Measurement.run_id == UUID(payload["run_id"]))
                .all()
            )
            assert measurements
            assert {row.workspace_id for row in measurements} == {
                DEVELOPMENT_SANDBOX_ID
            }
    finally:
        engine.dispose()


@pytest.mark.integration
def test_dormant_writes_inherit_existing_workspace_owners(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    """Dormant auth should preserve parent ownership across legacy write paths."""
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "false")
    _seed_catalog(guarded_database.database_url)

    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            company_run = Run(
                workspace_id=COMPANY_HISTORY_ID,
                name="Dormant company run",
                status="completed",
            )
            db.add(company_run)
            db.commit()
            company_run_id = str(company_run.id)

        with TestClient(app) as client:
            first = _upload(
                client,
                "dormant-company.csv",
                run_id=company_run_id,
            )
            assert first.status_code == 202, first.text
            payload = first.json()
            _run_next_ingestion()

            reprocessed = _upload(
                client,
                "dormant-company.csv",
                run_id=company_run_id,
                force_reprocess=True,
            )
            assert reprocessed.status_code == 202, reprocessed.text
            assert reprocessed.json()["data_source_id"] == payload["data_source_id"]
            _run_next_ingestion()

            with Session(engine) as db:
                company = _bundle(db, payload)
                company_measurement = company["measurements"][0]
                mapping = next(
                    item
                    for item in company["mappings"]
                    if item.column_name == UNKNOWN_COLUMN
                )
                assert company["file"].workspace_id == COMPANY_HISTORY_ID
                assert company["source"].workspace_id == COMPANY_HISTORY_ID
                assert company["job"].step_details["worker"]["workspace_id"] == str(
                    COMPANY_HISTORY_ID
                )

            curated = client.post(
                "/api/curation/measurements/mark-suspect",
                json={
                    "measurement_ids": [str(company_measurement.id)],
                    "reason": "Dormant company review",
                },
            )
            assert curated.status_code == 200, curated.text

            remapped = client.post(
                f"/api/curation/metric-mappings/{mapping.id}/remap",
                json={
                    "measurement_type_code": "glucose",
                    "reason": "Dormant company mapping",
                    "confirm_mapping": True,
                },
            )
            assert remapped.status_code == 200, remapped.text

        with Session(engine) as db:
            direct_job = IngestionPipeline(db).reprocess(
                payload["data_source_id"],
                actor="dormant-direct-service",
            )
            db.commit()
            assert direct_job.step_details["workspace_id"] == str(
                COMPANY_HISTORY_ID
            )
            assert {
                measurement.workspace_id
                for measurement in db.query(Measurement)
                .filter(Measurement.run_id == UUID(payload["run_id"]))
                .all()
            } == {COMPANY_HISTORY_ID}

            curation_actions = db.query(CurationAction).all()
            assert curation_actions
            assert {action.workspace_id for action in curation_actions} == {
                COMPANY_HISTORY_ID
            }
            jobs = (
                db.query(IngestionJob)
                .filter(IngestionJob.data_source_id == UUID(payload["data_source_id"]))
                .all()
            )
            assert jobs
            assert {
                job.step_details["worker"]["workspace_id"]
                for job in jobs
                if job.step_details and job.step_details.get("worker")
            } == {str(COMPANY_HISTORY_ID)}
    finally:
        engine.dispose()
