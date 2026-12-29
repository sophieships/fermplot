"""Tests for the CSV assay ingestion path (worker routing, pipeline, and DB round-trip)."""

import builtins
import hashlib
import io
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import ClassVar, cast

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.database import SessionLocal
from app.db.seeds.workspaces import LEGACY_QUARANTINE_ID
from app.models.domain import (
    AssayResult,
    DataSource,
    IngestionJob,
    Run,
    Sample,
    UploadedFile,
)
from app.services.ingestion_pipeline import (
    AssayRowResolutionError,
    CodedIngestionInputError,
    IngestionPipeline,
)
from app.services.initiating_authority import host_operator
from app.services.upload_storage import resolve_upload_path
from app.workers.ingestion import IngestionWorker, enqueue_assay_ingestion_job
from tests.unit_resolution_support import (
    create_run,
    ingest_session,
    keyed,
    prepare_ingest_env,
)


class _RecordingAssayPipeline:
    calls: ClassVar[list] = []

    def __init__(self, db, **kwargs):
        self.db = db

    def run_assay(self, **kwargs):
        self.calls.append(kwargs)
        job = kwargs["job"]
        job.actor = kwargs["actor"]
        job.status = "completed"
        job.completed_at = datetime.now(timezone.utc)
        self.db.flush()
        return job


@pytest.fixture(autouse=True)
def _reset_recording_pipeline():
    _RecordingAssayPipeline.calls = []


@pytest.mark.integration
def test_worker_routes_a_queued_assay_generation_to_run_assay(guarded_database):
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            run = Run(workspace_id=LEGACY_QUARANTINE_ID, name="assay routing", status="draft")
            db.add(run)
            db.flush()
            source = DataSource(
                workspace_id=LEGACY_QUARANTINE_ID, run_id=run.id, source_type="csv_upload"
            )
            db.add(source)
            db.flush()
            run_id = str(run.id)
            job_id = enqueue_assay_ingestion_job(
                db,
                host_operator("upload-user", LEGACY_QUARANTINE_ID),
                file_path="/tmp/assay.csv",
                data_source_id=str(source.id),
                run_id=run_id,
                timezone_name="UTC",
                actor="upload-user",
            ).id
            db.commit()
        with Session(engine) as db:
            result = IngestionWorker(
                db, pipeline_cls=cast(type[IngestionPipeline], _RecordingAssayPipeline)
            ).run_once(actor="worker")
        with Session(engine) as db:
            generation = db.get_one(IngestionJob, job_id)
            status, attempt = generation.status, generation.job_attempt
    finally:
        engine.dispose()

    assert result is not None and result.id == job_id
    assert (status, attempt) == ("completed", 1)
    (call,) = _RecordingAssayPipeline.calls
    assert (call["file_path"], call["run_id"]) == ("/tmp/assay.csv", run_id)


def _post_assay_upload(client, auth, filename, csv_content, run_id, *, timezone_name="UTC"):
    files = {"file": (filename, io.BytesIO(csv_content.encode("utf-8")), "text/csv")}
    return client.post(
        "/api/upload",
        data={"timezone": timezone_name, "run_id": run_id, "file_kind": "assay"},
        files=files,
        headers=keyed({"Authorization": auth}),
    )


@pytest.fixture
def staged_assay(requires_postgres, client, monkeypatch, tmp_path):
    """Return a function that uploads an assay CSV into a new run without ingesting it."""
    auth = prepare_ingest_env(monkeypatch, tmp_path)

    def stage(content: str, *, timezone_name="UTC", origin=None) -> SimpleNamespace:
        run_id = create_run("assay generation")
        with SessionLocal() as db:
            run = db.get_one(Run, run_id)
            run.origin_ts_utc = origin
            run.origin_kind = None if origin is None else "derived"
            db.commit()
        response = _post_assay_upload(
            client, auth, "assay.csv", content, run_id, timezone_name=timezone_name
        )
        assert response.status_code == 202, response.text
        payload = response.json()
        with SessionLocal() as db:
            source = db.get_one(DataSource, payload["data_source_id"])
            stored = db.get_one(UploadedFile, source.uploaded_file_id).file_path
        assert stored is not None
        return SimpleNamespace(
            run_id=run_id,
            job_id=payload["job_id"],
            source_id=payload["data_source_id"],
            path=resolve_upload_path(stored),
        )

    return stage


def _ingest() -> None:
    with SessionLocal() as db:
        assert IngestionWorker(db, heartbeat_session_factory=None).run_once() is not None


def _error_detail(job_id: str) -> dict:
    with SessionLocal() as db:
        detail = db.get_one(IngestionJob, job_id).error_detail
    assert detail is not None
    return detail


def _assay_step(job_id: str) -> dict:
    with SessionLocal() as db:
        steps = db.get_one(IngestionJob, job_id).step_details
    assert steps is not None
    return steps["assay_ingest"]


def _only_sample(run_id: str) -> Sample:
    with SessionLocal() as db:
        return db.query(Sample).filter(Sample.run_id == run_id).one()


@pytest.mark.integration
@pytest.mark.core
def test_assay_ingest_coalesces_compatible_sample_metadata(staged_assay):
    staged = staged_assay(
        "sample_code,sample_name,sample_time_hours,sample_timestamp,phase_label,"
        "analyte,value,unit\n"
        "S-1,,8,,,glucose,4.2,g/L\n"
        "S-1,Enriched,,2025-01-01T02:00:00-06:00,Production,lactate_conc,1.1,g/L\n"
        "S-1,Enriched,8,2025-01-01T08:00:00Z,Production,glutamine_conc,0.2,g/L\n",
        timezone_name="America/Chicago",
    )

    _ingest()

    sample = _only_sample(staged.run_id)
    assert (sample.sample_name, sample.phase_label) == ("Enriched", "Production")
    assert sample.sample_time_hours == 8.0
    assert sample.sample_ts_utc == datetime(2025, 1, 1, 8, tzinfo=timezone.utc)
    assert sample.sample_ts_raw == "2025-01-01T02:00:00-06:00"
    assert sample.timezone is None
    with SessionLocal() as db:
        results = db.query(AssayResult).filter(AssayResult.run_id == staged.run_id).all()
    assert [result.sample_id for result in results] == [sample.id] * 3


@pytest.mark.integration
@pytest.mark.core
def test_assay_ingest_places_a_timestamp_on_a_derived_run_origin(staged_assay):
    staged = staged_assay(
        "sample_code,sample_timestamp,analyte,value,unit\n"
        "S-1,2025-01-01T08:00:00Z,glucose,4.2,g/L\n",
        timezone_name="America/Chicago",
        origin=datetime(2025, 1, 1, tzinfo=timezone.utc),
    )

    _ingest()

    sample = _only_sample(staged.run_id)
    assert sample.sample_ts_utc == datetime(2025, 1, 1, 8, tzinfo=timezone.utc)
    assert sample.sample_ts_raw == "2025-01-01T08:00:00Z"
    assert sample.sample_time_hours == 8.0
    assert sample.timezone is None
    assert (sample.time_source, sample.source_type) == ("export", "csv_upload")


@pytest.mark.integration
@pytest.mark.core
def test_assay_ingest_hours_anchor_omits_timezone(staged_assay):
    staged = staged_assay(
        "sample_code,sample_time_hours,analyte,value,unit\nS-1,8,glucose,4.2,g/L\n",
        timezone_name="America/Chicago",
    )

    _ingest()

    sample = _only_sample(staged.run_id)
    assert (sample.sample_time_hours, sample.sample_ts_utc, sample.timezone) == (8.0, None, None)


@pytest.mark.integration
@pytest.mark.core
def test_assay_ingest_invalid_csv_fails_the_generation(staged_assay):
    staged = staged_assay("sample_code,sample_time_hours,value,unit\nS-1,8,4.2,g/L\n")

    with pytest.raises(CodedIngestionInputError, match="Assay CSV parse failed"):
        _ingest()

    assert _error_detail(staged.job_id)["code"] == "assay_csv_invalid"


@pytest.mark.integration
@pytest.mark.core
def test_assay_ingest_opens_and_parses_retained_source_once(staged_assay, monkeypatch):
    """Summary metadata is derived from the first parse, not a second read (#665)."""
    content = "sample_code,sample_time_hours,analyte,value,unit\nS-1,8,glucose,4.2,g/L\n"
    staged = staged_assay(content)
    real_open = builtins.open
    opened = []

    def recording_open(file, *args, **kwargs):
        opened.append(str(file))
        return real_open(file, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(builtins, "open", recording_open)
        _ingest()

    assert opened.count(str(staged.path)) == 1
    summary = _assay_step(staged.job_id)
    assert summary["rows_parsed"] == 1
    assert summary["source_checksum"] == hashlib.sha256(content.encode()).hexdigest()
    assert summary["original_columns"] == [
        "sample_code",
        "sample_time_hours",
        "analyte",
        "value",
        "unit",
    ]


@pytest.mark.integration
@pytest.mark.core
def test_replaced_assay_source_fails_with_stable_checksum_code(staged_assay):
    """A replacement between intake and parse is coded before row validation (#665)."""
    original = "sample_code,sample_time_hours,analyte,value,unit\nS-1,8,glucose,4.2,g/L\n"
    replacement = original.replace("4.2", "9.9")
    staged = staged_assay(original)
    staged.path.write_text(replacement, encoding="utf-8")

    with pytest.raises(CodedIngestionInputError) as caught:
        _ingest()

    assert caught.value.code == "source_checksum_mismatch"
    detail = _error_detail(staged.job_id)
    assert detail["code"] == "source_checksum_mismatch"
    assert detail["data_source_id"] == staged.source_id
    assert detail["expected_checksum"] == hashlib.sha256(original.encode()).hexdigest()
    assert detail["actual_checksum"] == hashlib.sha256(replacement.encode()).hexdigest()


@pytest.mark.integration
@pytest.mark.core
def test_assay_upload_creates_linked_samples_and_results(
    requires_postgres, client, monkeypatch, tmp_path
):
    from app.models.domain import AuditLog, MeasurementType, Unit

    auth = ingest_session()
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    tmp_path.mkdir(exist_ok=True)

    with SessionLocal() as db:
        assert db.query(MeasurementType).filter(MeasurementType.code == "glucose").first()
        assert db.query(MeasurementType).filter(MeasurementType.code == "do").first()
        assert db.query(Unit).filter(Unit.symbol == "g/L").first()
        assert db.query(Unit).filter(Unit.symbol == "%").first()

    run_id = create_run("assay-roundtrip-run")
    csv_content = (
        "sample_code,sample_time_hours,sample_timestamp,analyte,value,unit,method,"
        "preparation,dilution_factor,deviation_note,quality\n"
        "S-1,,2025-01-01T08:00:00Z,glucose,4.2,g/L,HPLC,filtered supernatant,5,late draw,good\n"
        "S-1,,2025-01-01T08:00:00Z,do,80.0,%,probe,,,,suspect\n"
        "S-2,24,,glucose,3.1,g/L,HPLC,filtered supernatant,2,,good\n"
    )

    response = _post_assay_upload(client, auth, "assay.csv", csv_content, run_id)
    assert response.status_code == 202, response.text
    payload = response.json()
    assert payload["run_id"] == run_id
    assert payload["is_duplicate"] is False

    with SessionLocal() as db:
        assert IngestionWorker(db, heartbeat_session_factory=None).run_once() is not None

    detail = client.get(
        f"/api/ingestions/{payload['job_id']}",
        headers={"Authorization": auth},
    )
    assert detail.status_code == 200, detail.text
    assert detail.json()["result"]["rows_processed"] == 3
    assert detail.json()["result"]["data_revision"] == "1"

    headers = {"Authorization": auth}
    samples = client.get(f"/api/runs/{run_id}/samples", headers=headers).json()
    assert samples["total"] == 2
    sample_by_code = {s["sample_code"]: s for s in samples["samples"]}
    assert set(sample_by_code) == {"S-1", "S-2"}

    s1 = sample_by_code["S-1"]
    assert s1["sample_ts_utc"] is not None
    assert s1["time_source"] == "export"
    assert s1["source_type"] == "csv_upload"
    assert sample_by_code["S-2"]["sample_time_hours"] == 24.0

    results = client.get(f"/api/runs/{run_id}/assay-results", headers=headers).json()
    assert results["total"] == 3
    assert all(r["run_id"] == run_id for r in results["assay_results"])

    s1_results = [r for r in results["assay_results"] if r["sample_id"] == s1["id"]]
    assert len(s1_results) == 2
    assert {r["metric_code"] for r in s1_results} == {"glucose", "do"}

    glucose_s1 = next(r for r in s1_results if r["metric_code"] == "glucose")
    assert glucose_s1["value_numeric"] == 4.2
    assert glucose_s1["unit_symbol"] == "g/L"
    assert glucose_s1["method"] == "HPLC"
    assert glucose_s1["preparation"] == "filtered supernatant"
    assert glucose_s1["dilution_factor"] == 5.0
    assert glucose_s1["quality"] == "good"
    metadata = glucose_s1["metadata"]
    assert metadata["deviation_note"] == "late draw"
    assert (metadata["source_row_number"], metadata["source_field"]) == (2, "value")

    do_s1 = next(r for r in s1_results if r["metric_code"] == "do")
    assert do_s1["value_numeric"] == 80.0
    assert do_s1["unit_symbol"] == "%"
    assert do_s1["quality"] == "suspect"

    s2 = sample_by_code["S-2"]
    s2_results = [r for r in results["assay_results"] if r["sample_id"] == s2["id"]]
    assert len(s2_results) == 1
    assert s2_results[0]["value_numeric"] == 3.1
    assert s2_results[0]["dilution_factor"] == 2.0

    created_ids = [s["id"] for s in samples["samples"]] + [
        r["id"] for r in results["assay_results"]
    ]
    with SessionLocal() as db:
        assert db.get_one(Run, run_id).data_revision == 1
        assert db.query(AuditLog).filter(AuditLog.target_id.in_(created_ids)).count() == 0
        (generation,) = (
            db.query(AuditLog)
            .filter(AuditLog.target_id == payload["job_id"], AuditLog.action == "ingest")
            .all()
        )
    assert generation.target_type == "ingestion_job"
    assert generation.after_json == {
        "data_source_id": payload["data_source_id"],
        "run_id": run_id,
        "samples_created": 2,
        "assay_results_created": 3,
    }
    step = _assay_step(payload["job_id"])
    assert (step["samples_created"], step["assay_results_created"]) == (2, 3)


@pytest.mark.integration
@pytest.mark.core
def test_assay_upload_partial_failure_is_atomic(requires_postgres, client, monkeypatch, tmp_path):
    auth = ingest_session()
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    tmp_path.mkdir(exist_ok=True)

    run_id = create_run("assay-atomic-run")
    csv_content = (
        "sample_code,sample_time_hours,analyte,value,unit\n"
        "S-1,8,glucose,4.2,g/L\n"
        "S-2,24,not_a_real_metric,3.1,g/L\n"
    )

    response = _post_assay_upload(client, auth, "assay-atomic.csv", csv_content, run_id)
    assert response.status_code == 202, response.text
    payload = response.json()
    with SessionLocal() as db:
        with pytest.raises(AssayRowResolutionError, match="unknown analyte"):
            IngestionWorker(db, heartbeat_session_factory=None).run_once()

    detail = client.get(
        f"/api/ingestions/{payload['job_id']}",
        headers={"Authorization": auth},
    )
    assert detail.status_code == 200, detail.text
    assert detail.json()["status"] == "dead_letter"
    assert detail.json()["error_code"] == "unknown_analyte"
    assert detail.json()["current_step"] == "assay_ingest"
    assert detail.json()["safe_error_message"] == (
        "A row names an analyte that is not in the metric catalog."
    )

    with SessionLocal() as db:
        assert db.query(Sample).filter(Sample.run_id == run_id).count() == 0
        assert db.query(AssayResult).filter(AssayResult.run_id == run_id).count() == 0
        data_source = db.query(DataSource).filter(DataSource.run_id == run_id).first()
        assert data_source is not None
        job = db.query(IngestionJob).filter(IngestionJob.data_source_id == data_source.id).first()
        assert job is not None
        assert job.status == "dead_letter"
        assert job.failure_kind == "permanent"
        assert db.get_one(Run, run_id).data_revision == 0
        assert "unknown analyte" in (job.error_message or "")
        assert job.error_detail["code"] == "unknown_analyte"
        assert _error_detail(payload["job_id"])["analyte"] == "not_a_real_metric"
        assert job.error_detail["step"] == "assay_ingest"
        uploaded_file = db.get(UploadedFile, data_source.uploaded_file_id)
        assert uploaded_file is not None
        assert uploaded_file.status == "failed"


@pytest.mark.integration
@pytest.mark.core
def test_unknown_unit_dead_letters_and_a_catalog_alias_makes_the_retry_succeed(
    requires_postgres, client, monkeypatch, tmp_path
):
    """#661."""
    from app.models.domain import Unit, UnitAlias

    auth = ingest_session()
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    tmp_path.mkdir(exist_ok=True)

    run_id = create_run("assay-catalog-retry-run")
    csv_content = (
        "sample_code,sample_time_hours,analyte,value,unit\nS-1,8,glucose,4.2,gramsPerLitre\n"
    )
    response = _post_assay_upload(client, auth, "assay-catalog-retry.csv", csv_content, run_id)
    assert response.status_code == 202, response.text
    job_id = response.json()["job_id"]

    with SessionLocal() as db:
        with pytest.raises(AssayRowResolutionError, match="unknown unit"):
            IngestionWorker(db, heartbeat_session_factory=None).run_once()

    detail = client.get(f"/api/ingestions/{job_id}", headers={"Authorization": auth}).json()
    assert detail["status"] == "dead_letter"
    assert detail["error_code"] == "unknown_unit"
    assert _error_detail(job_id)["unit"] == "gramsPerLitre"
    assert detail["current_step"] == "assay_ingest"
    with SessionLocal() as db:
        data_source = db.query(DataSource).filter(DataSource.run_id == run_id).one()
        uploaded_file = db.get_one(UploadedFile, data_source.uploaded_file_id)
        assert uploaded_file.status == "failed"
        gram_per_litre = db.query(Unit).filter(Unit.symbol == "g/L").one()
        db.add(UnitAlias(unit_id=gram_per_litre.id, alias="gramsPerLitre"))
        db.commit()

    accepted = client.post(
        f"/api/ingestions/{job_id}/retry", headers=keyed({"Authorization": auth})
    )
    assert accepted.status_code == 202, accepted.text
    assert accepted.json()["status"] == "pending"

    with SessionLocal() as db:
        assert IngestionWorker(db, heartbeat_session_factory=None).run_once() is not None

    detail = client.get(f"/api/ingestions/{job_id}", headers={"Authorization": auth}).json()
    assert detail["status"] == "completed"
    with SessionLocal() as db:
        assert db.query(AssayResult).filter(AssayResult.run_id == run_id).count() == 1
        data_source = db.query(DataSource).filter(DataSource.run_id == run_id).one()
        assert db.get_one(UploadedFile, data_source.uploaded_file_id).status == "completed"


@pytest.mark.integration
def test_timestamp_only_csv_projects_new_and_reconciled_samples(
    requires_postgres, client, monkeypatch, tmp_path
):
    from app.models.domain import AuditLog

    auth = ingest_session()
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    run_id = create_run("timestamp CSV reconciliation")
    with SessionLocal() as db:
        run = db.get_one(Run, run_id)
        run.origin_ts_utc = datetime(2025, 1, 1, tzinfo=timezone.utc)
        run.origin_kind = "declared"
        db.add(Sample(run_id=run.id, sample_code="existing"))
        db.commit()
    response = _post_assay_upload(
        client,
        auth,
        "timestamp-only.csv",
        "sample_code,sample_timestamp,analyte,value,unit\n"
        "existing,2025-01-01T02:00:00Z,glucose,7,g/L\n"
        "new,2025-01-01T03:00:00Z,glucose,8,g/L\n",
        run_id,
    )
    assert response.status_code == 202, response.text
    with SessionLocal() as db:
        job = IngestionWorker(db, heartbeat_session_factory=None).run_once()
        assert job.status == "completed", job.error_message
    with SessionLocal() as db:
        samples = db.query(Sample).filter(Sample.run_id == run_id).all()
        assert {sample.sample_code: sample.sample_time_hours for sample in samples} == {
            "existing": 2.0,
            "new": 3.0,
        }
        assert db.get_one(Run, run_id).data_revision == 1
        existing = next(sample for sample in samples if sample.sample_code == "existing")
        (filled,) = db.query(AuditLog).filter(AuditLog.target_id == str(existing.id)).all()
        (generation,) = (
            db.query(AuditLog)
            .filter(AuditLog.target_id == str(job.id), AuditLog.action == "ingest")
            .all()
        )
    assert (filled.action, filled.target_type) == ("update", "sample")
    assert (filled.before_json["sample_time_hours"], filled.after_json["sample_time_hours"]) == (
        None,
        2.0,
    )
    assert generation.after_json["samples_created"] == 1
    assert generation.after_json["assay_results_created"] == 2


@pytest.mark.integration
def test_a_rejected_generation_audit_row_fails_the_generation_and_commits_nothing(
    requires_postgres, client, monkeypatch, tmp_path, request
):
    from sqlalchemy.exc import DBAPIError

    auth = ingest_session()
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    run_id = create_run("assay generation audit refused")
    response = _post_assay_upload(
        client,
        auth,
        "audit-refused.csv",
        "sample_code,sample_time_hours,analyte,value,unit\nS-1,8,glucose,4.2,g/L\n",
        run_id,
    )
    assert response.status_code == 202, response.text
    request.getfixturevalue("rejecting_audit")
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUDIT_STRICT", "false")

    with SessionLocal() as db:
        with pytest.raises(DBAPIError, match="forced audit failure"):
            IngestionWorker(db, heartbeat_session_factory=None).run_once()

    with SessionLocal() as db:
        assert db.query(Sample).filter(Sample.run_id == run_id).count() == 0
        assert db.query(AssayResult).filter(AssayResult.run_id == run_id).count() == 0
        assert db.get_one(Run, run_id).data_revision == 0
        assert db.get_one(IngestionJob, response.json()["job_id"]).status != "completed"
