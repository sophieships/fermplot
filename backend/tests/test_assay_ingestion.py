"""Tests for the CSV assay ingestion path (worker routing, pipeline, and DB round-trip)."""

import builtins
import hashlib
import io
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from app.models.domain import IngestionJob, Run
from app.services import ingestion_pipeline
from app.services.audit_context import AuditContext
from app.services.ingestion_pipeline import (
    AssayRowResolutionError,
    CodedIngestionInputError,
    IngestionPipeline,
)
from app.workers.ingestion import IngestionWorker, enqueue_assay_ingestion_job


def _write_csv(content: str) -> str:
    tmpdir = tempfile.mkdtemp()
    path = Path(tmpdir) / "assay.csv"
    path.write_text(content, encoding="utf-8")
    return str(path)


# ------------------------------------------------------------------
# Worker routing
# ------------------------------------------------------------------


class _FakeQuery:
    def __init__(self, jobs):
        self.jobs = jobs

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def with_for_update(self, *, skip_locked=False, **kwargs):
        return self

    def first(self):
        return next((job for job in self.jobs if job.status == "pending"), None)


class _FakeDB:
    def __init__(self):
        self.jobs = []
        self.query_obj = _FakeQuery(self.jobs)

    def add(self, obj):
        if isinstance(obj, IngestionJob):
            self.jobs.append(obj)

    def flush(self):
        for job in self.jobs:
            if job.id is None:
                job.id = uuid4()
            if job.created_at is None:
                job.created_at = datetime.now(timezone.utc)
            if job.updated_at is None:
                job.updated_at = datetime.now(timezone.utc)

    def query(self, model):
        assert model is IngestionJob
        return self.query_obj


class _RecordingAssayPipeline:
    calls: list = []

    def __init__(self, db):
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


def test_enqueue_assay_ingestion_job_sets_assay_payload():
    """The assay enqueue helper should stamp an 'assay' worker payload."""
    db = _FakeDB()
    job = enqueue_assay_ingestion_job(
        db,
        file_path="/tmp/assay.csv",
        data_source_id=str(uuid4()),
        run_id="run-1",
        timezone_name="UTC",
        actor="upload-user",
    )

    assert job.status == "pending"
    assert job.step_details["worker"]["kind"] == "assay"
    assert job.step_details["worker"]["file_path"] == "/tmp/assay.csv"
    assert job.step_details["worker"]["run_id"] == "run-1"


def test_worker_routes_assay_job_to_run_assay():
    """A claimed assay job should be routed to the pipeline's run_assay path."""
    db = _FakeDB()
    job = enqueue_assay_ingestion_job(
        db,
        file_path="/tmp/assay.csv",
        data_source_id=str(uuid4()),
        run_id=str(uuid4()),
        timezone_name="UTC",
        actor="upload-user",
    )

    result = IngestionWorker(db, pipeline_cls=_RecordingAssayPipeline).run_once(actor="worker")

    assert result is job
    assert job.status == "completed"
    assert job.job_attempt == 1
    assert len(_RecordingAssayPipeline.calls) == 1
    assert _RecordingAssayPipeline.calls[0]["file_path"] == "/tmp/assay.csv"
    assert _RecordingAssayPipeline.calls[0]["job"] is job


# ------------------------------------------------------------------
# Pipeline assay step
# ------------------------------------------------------------------


def _fake_creators(monkeypatch):
    created_samples: list = []
    created_results: list = []

    def fake_create_sample(db, *, ctx, run_id, sample_code, **kwargs):
        created_samples.append((sample_code, kwargs))
        return SimpleNamespace(id=uuid4(), run_id=run_id, sample_code=sample_code)

    def fake_create_assay_result(db, *, ctx, sample, metric, unit, **kwargs):
        created_results.append((sample.sample_code, metric.code, unit.symbol, kwargs))
        return SimpleNamespace(id=uuid4())

    monkeypatch.setattr(ingestion_pipeline, "create_sample", fake_create_sample)
    monkeypatch.setattr(ingestion_pipeline, "create_assay_result", fake_create_assay_result)
    return created_samples, created_results


def test_step_assay_ingest_groups_samples_and_creates_results(monkeypatch):
    """Rows should collapse to one sample per code with one result each, fields intact."""
    path = _write_csv(
        "sample_code,sample_time_hours,analyte,value,unit,method,preparation,"
        "dilution_factor,deviation_note\n"
        "S-1,8,glucose,4.2,g/L,HPLC,filtered,5,late draw\n"
        "S-1,8,lactate,1.1,g/L,,,,\n"
        "S-2,24,glucose,3.0,g/L,,,,\n"
    )
    glucose = SimpleNamespace(id=uuid4(), code="glucose", current_version=2)
    lactate = SimpleNamespace(id=uuid4(), code="lactate", current_version=1)
    unit = SimpleNamespace(id=uuid4(), symbol="g/L")

    pipeline = IngestionPipeline(MagicMock())
    monkeypatch.setattr(
        pipeline,
        "_resolve_assay_lookups",
        lambda rows: ({"glucose": glucose, "lactate": lactate}, {"g/L": unit}),
    )
    created_samples, created_results = _fake_creators(monkeypatch)

    job = IngestionJob(id=uuid4(), data_source_id=uuid4(), status="running", step_details={})
    ctx = AuditContext(actor_name="worker", source="worker")
    pipeline._step_assay_ingest(job, path, str(uuid4()), "UTC", str(uuid4()), ctx)

    assert [code for code, _ in created_samples] == ["S-1", "S-2"]
    assert len(created_results) == 3
    assert job.step_details["assay_ingest"]["samples_created"] == 2
    assert job.step_details["assay_ingest"]["assay_results_created"] == 3

    first_kwargs = created_results[0][3]
    assert first_kwargs["value_numeric"] == 4.2
    assert first_kwargs["method"] == "HPLC"
    assert first_kwargs["preparation"] == "filtered"
    assert first_kwargs["dilution_factor"] == 5.0
    assert first_kwargs["result_metadata"] == {"deviation_note": "late draw"}


def test_step_assay_ingest_coalesces_compatible_sample_metadata(monkeypatch):
    """Sample creation should retain compatible metadata contributed by later rows."""
    path = _write_csv(
        "sample_code,sample_name,sample_time_hours,sample_timestamp,phase_label,"
        "analyte,value,unit\n"
        "S-1,,8,,,glucose,4.2,g/L\n"
        "S-1,Enriched,,2025-01-01T02:00:00-06:00,Production,lactate,1.1,g/L\n"
        "S-1,Enriched,8,2025-01-01T08:00:00Z,Production,ethanol,0.2,g/L\n"
    )
    metrics = {
        code: SimpleNamespace(id=uuid4(), code=code, current_version=1)
        for code in ("glucose", "lactate", "ethanol")
    }
    unit = SimpleNamespace(id=uuid4(), symbol="g/L")
    pipeline = IngestionPipeline(MagicMock())
    monkeypatch.setattr(
        pipeline,
        "_resolve_assay_lookups",
        lambda rows: (metrics, {"g/L": unit}),
    )
    created_samples, created_results = _fake_creators(monkeypatch)

    job = IngestionJob(id=uuid4(), data_source_id=uuid4(), status="running", step_details={})
    ctx = AuditContext(actor_name="worker", source="worker")
    pipeline._step_assay_ingest(
        job,
        path,
        str(uuid4()),
        "America/Chicago",
        str(uuid4()),
        ctx,
    )

    assert len(created_samples) == 1
    assert len(created_results) == 3
    _, kwargs = created_samples[0]
    assert kwargs["sample_name"] == "Enriched"
    assert kwargs["sample_time_hours"] == 8.0
    assert kwargs["sample_ts_utc"] == datetime(2025, 1, 1, 8, tzinfo=timezone.utc)
    assert kwargs["sample_ts_raw"] == "2025-01-01T02:00:00-06:00"
    assert kwargs["timezone"] is None
    assert kwargs["phase_label"] == "Production"


def test_step_assay_ingest_passes_timestamp_anchor_to_sample(monkeypatch):
    """A timestamp-anchored row should carry ts/timezone/provenance onto the sample."""
    path = _write_csv(
        "sample_code,sample_timestamp,analyte,value,unit\n"
        "S-1,2025-01-01T08:00:00Z,glucose,4.2,g/L\n"
    )
    glucose = SimpleNamespace(id=uuid4(), code="glucose", current_version=1)
    unit = SimpleNamespace(id=uuid4(), symbol="g/L")
    pipeline = IngestionPipeline(MagicMock())
    monkeypatch.setattr(
        pipeline, "_resolve_assay_lookups", lambda rows: ({"glucose": glucose}, {"g/L": unit})
    )
    created_samples, _ = _fake_creators(monkeypatch)

    job = IngestionJob(id=uuid4(), data_source_id=uuid4(), status="running", step_details={})
    ctx = AuditContext(actor_name="worker", source="worker")
    pipeline._step_assay_ingest(job, path, str(uuid4()), "America/Chicago", str(uuid4()), ctx)

    assert len(created_samples) == 1
    _, kwargs = created_samples[0]
    assert kwargs["sample_ts_utc"] is not None
    assert kwargs["sample_ts_raw"] == "2025-01-01T08:00:00Z"
    assert kwargs["sample_time_hours"] is None
    assert kwargs["timezone"] is None
    assert kwargs["time_source"] == "export"
    assert kwargs["source_type"] == "csv_upload"


def test_step_assay_ingest_hours_anchor_omits_timezone(monkeypatch):
    """An hours-anchored row should not stamp a timezone onto the sample."""
    path = _write_csv("sample_code,sample_time_hours,analyte,value,unit\nS-1,8,glucose,4.2,g/L\n")
    glucose = SimpleNamespace(id=uuid4(), code="glucose", current_version=1)
    unit = SimpleNamespace(id=uuid4(), symbol="g/L")
    pipeline = IngestionPipeline(MagicMock())
    monkeypatch.setattr(
        pipeline, "_resolve_assay_lookups", lambda rows: ({"glucose": glucose}, {"g/L": unit})
    )
    created_samples, _ = _fake_creators(monkeypatch)

    job = IngestionJob(id=uuid4(), data_source_id=uuid4(), status="running", step_details={})
    ctx = AuditContext(actor_name="worker", source="worker")
    pipeline._step_assay_ingest(job, path, str(uuid4()), "America/Chicago", str(uuid4()), ctx)

    _, kwargs = created_samples[0]
    assert kwargs["sample_time_hours"] == 8.0
    assert kwargs["sample_ts_utc"] is None
    assert kwargs["timezone"] is None


def test_step_assay_ingest_unknown_analyte_fails_job(monkeypatch):
    """An analyte missing from the registry should fail the job, not skip the row."""
    path = _write_csv(
        "sample_code,sample_time_hours,analyte,value,unit\nS-1,8,mystery,4.2,g/L\n"
    )
    unit = SimpleNamespace(id=uuid4(), symbol="g/L")
    pipeline = IngestionPipeline(MagicMock())
    monkeypatch.setattr(pipeline, "_resolve_assay_lookups", lambda rows: ({}, {"g/L": unit}))
    _fake_creators(monkeypatch)

    job = IngestionJob(id=uuid4(), data_source_id=uuid4(), status="running", step_details={})
    ctx = AuditContext(actor_name="worker", source="worker")

    with pytest.raises(AssayRowResolutionError, match="unknown analyte"):
        pipeline._step_assay_ingest(job, path, str(uuid4()), "UTC", str(uuid4()), ctx)

    assert job.error_detail["code"] == "unknown_analyte"
    assert job.error_detail["analyte"] == "mystery"


def test_step_assay_ingest_unknown_unit_fails_job(monkeypatch):
    """A unit missing from the registry should fail the job with a row-scoped error."""
    path = _write_csv(
        "sample_code,sample_time_hours,analyte,value,unit\nS-1,8,glucose,4.2,furlongs\n"
    )
    glucose = SimpleNamespace(id=uuid4(), code="glucose", current_version=1)
    pipeline = IngestionPipeline(MagicMock())
    monkeypatch.setattr(
        pipeline, "_resolve_assay_lookups", lambda rows: ({"glucose": glucose}, {})
    )
    _fake_creators(monkeypatch)

    job = IngestionJob(id=uuid4(), data_source_id=uuid4(), status="running", step_details={})
    ctx = AuditContext(actor_name="worker", source="worker")

    with pytest.raises(AssayRowResolutionError, match="unknown unit"):
        pipeline._step_assay_ingest(job, path, str(uuid4()), "UTC", str(uuid4()), ctx)

    assert job.error_detail["code"] == "unknown_unit"
    assert job.error_detail["unit"] == "furlongs"


def test_step_assay_ingest_invalid_csv_fails_job(monkeypatch):
    """A structurally invalid assay CSV should fail the parse step clearly."""
    path = _write_csv("sample_code,sample_time_hours,value,unit\nS-1,8,4.2,g/L\n")
    pipeline = IngestionPipeline(MagicMock())
    _fake_creators(monkeypatch)

    job = IngestionJob(id=uuid4(), data_source_id=uuid4(), status="running", step_details={})
    ctx = AuditContext(actor_name="worker", source="worker")

    with pytest.raises(ValueError, match="Assay CSV parse failed"):
        pipeline._step_assay_ingest(job, path, str(uuid4()), "UTC", str(uuid4()), ctx)

    assert job.error_detail["code"] == "assay_csv_invalid"


def test_step_assay_ingest_opens_and_parses_retained_source_once(monkeypatch):
    """Summary metadata is derived from the first parse, not a second read (#665)."""
    content = "sample_code,sample_time_hours,analyte,value,unit\nS-1,8,glucose,4.2,g/L\n"
    path = _write_csv(content)
    expected_checksum = hashlib.sha256(content.encode()).hexdigest()
    glucose = SimpleNamespace(id=uuid4(), code="glucose", current_version=1)
    unit = SimpleNamespace(id=uuid4(), symbol="g/L")
    pipeline = IngestionPipeline(MagicMock())
    monkeypatch.setattr(
        pipeline, "_resolve_assay_lookups", lambda rows: ({"glucose": glucose}, {"g/L": unit})
    )
    _fake_creators(monkeypatch)

    real_open = builtins.open
    open_calls = 0

    def counting_open(*args, **kwargs):
        nonlocal open_calls
        open_calls += 1
        return real_open(*args, **kwargs)

    monkeypatch.setattr(builtins, "open", counting_open)
    job = IngestionJob(id=uuid4(), data_source_id=uuid4(), status="running", step_details={})
    ctx = AuditContext(actor_name="worker", source="worker")

    pipeline._step_assay_ingest(
        job,
        path,
        str(uuid4()),
        "UTC",
        str(uuid4()),
        ctx,
        expected_checksum=expected_checksum,
    )

    assert open_calls == 1
    assert job.step_details["assay_ingest"]["rows_parsed"] == 1
    assert job.step_details["assay_ingest"]["source_checksum"] == expected_checksum
    assert job.step_details["assay_ingest"]["original_columns"] == [
        "sample_code",
        "sample_time_hours",
        "analyte",
        "value",
        "unit",
    ]


def test_replaced_assay_source_fails_with_stable_checksum_code(monkeypatch):
    """A replacement between intake and parse is coded before row validation (#665)."""
    original = "sample_code,sample_time_hours,analyte,value,unit\nS-1,8,glucose,4.2,g/L\n"
    path = _write_csv(original)
    expected_checksum = hashlib.sha256(original.encode()).hexdigest()
    Path(path).write_text(
        "sample_code,sample_time_hours,analyte,value,unit\nS-1,8,glucose,9.9,g/L\n",
        encoding="utf-8",
    )
    pipeline = IngestionPipeline(MagicMock())
    _fake_creators(monkeypatch)
    job = IngestionJob(id=uuid4(), data_source_id=uuid4(), status="running", step_details={})
    ctx = AuditContext(actor_name="worker", source="worker")

    with pytest.raises(CodedIngestionInputError) as caught:
        pipeline._step_assay_ingest(
            job,
            path,
            str(uuid4()),
            "UTC",
            str(uuid4()),
            ctx,
            expected_checksum=expected_checksum,
        )

    assert caught.value.code == "assay_source_checksum_mismatch"
    assert job.error_detail["code"] == "assay_source_checksum_mismatch"
    assert job.error_detail["expected_checksum"] == expected_checksum
    assert job.error_detail["actual_checksum"] != expected_checksum


# ------------------------------------------------------------------
# DB-backed round-trip
# ------------------------------------------------------------------


def _set_api_key(monkeypatch, api_key: str) -> None:
    import hashlib

    monkeypatch.setenv("API_KEY_HASH", hashlib.sha256(api_key.encode()).hexdigest())


def _post_assay_upload(client, api_key, filename, csv_content, run_id):
    files = {"file": (filename, io.BytesIO(csv_content.encode("utf-8")), "text/csv")}
    return client.post(
        "/api/upload",
        data={"timezone": "UTC", "run_id": run_id, "file_kind": "assay"},
        files=files,
        headers={"X-Api-Key": api_key},
    )


def _create_run(name: str) -> str:
    from app.db.database import SessionLocal
    from app.db.seeds.workspaces import LEGACY_QUARANTINE_ID
    from app.models.domain import Run

    with SessionLocal() as db:
        run = Run(
            workspace_id=LEGACY_QUARANTINE_ID,
            name=name,
            status="completed",
            timezone="UTC",
        )
        db.add(run)
        db.commit()
        db.refresh(run)
        return str(run.id)


@pytest.mark.integration
def test_assay_upload_creates_linked_samples_and_results(
    requires_postgres, client, monkeypatch, tmp_path
):
    """An assay upload should create run-linked, audited samples and results end-to-end."""
    from app.api.endpoints import upload as upload_endpoint
    from app.db.database import SessionLocal
    from app.models.domain import AuditLog, MeasurementType, Unit

    api_key = "test-assay-roundtrip-key"
    _set_api_key(monkeypatch, api_key)
    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    tmp_path.mkdir(exist_ok=True)

    with SessionLocal() as db:
        assert db.query(MeasurementType).filter(MeasurementType.code == "glucose").first()
        assert db.query(MeasurementType).filter(MeasurementType.code == "do").first()
        assert db.query(Unit).filter(Unit.symbol == "g/L").first()
        assert db.query(Unit).filter(Unit.symbol == "%").first()

    run_id = _create_run("assay-roundtrip-run")
    # S-1 carries two analytes on a timestamp anchor; S-2 uses an hours anchor.
    csv_content = (
        "sample_code,sample_time_hours,sample_timestamp,analyte,value,unit,method,"
        "preparation,dilution_factor,deviation_note,quality\n"
        "S-1,,2025-01-01T08:00:00Z,glucose,4.2,g/L,HPLC,filtered supernatant,5,late draw,good\n"
        "S-1,,2025-01-01T08:00:00Z,do,80.0,%,probe,,,,suspect\n"
        "S-2,24,,glucose,3.1,g/L,HPLC,filtered supernatant,2,,good\n"
    )

    response = _post_assay_upload(client, api_key, "assay.csv", csv_content, run_id)
    assert response.status_code == 202, response.text
    payload = response.json()
    assert payload["run_id"] == run_id
    assert payload["is_duplicate"] is False

    with SessionLocal() as db:
        assert IngestionWorker(db, heartbeat_session_factory=None).run_once() is not None

    detail = client.get(
        f"/api/ingestions/{payload['job_id']}",
        headers={"X-Api-Key": api_key},
    )
    assert detail.status_code == 200, detail.text
    assert detail.json()["result"]["rows_processed"] == 3
    assert detail.json()["result"]["data_revision"] == "1"

    headers = {"X-Api-Key": api_key}
    samples = client.get(f"/api/runs/{run_id}/samples", headers=headers).json()
    assert samples["total"] == 2
    sample_by_code = {s["sample_code"]: s for s in samples["samples"]}
    assert set(sample_by_code) == {"S-1", "S-2"}

    # Timestamp anchor and ingest provenance round-trip onto the sample.
    s1 = sample_by_code["S-1"]
    assert s1["sample_ts_utc"] is not None
    assert s1["time_source"] == "export"
    assert s1["source_type"] == "csv_upload"
    assert sample_by_code["S-2"]["sample_time_hours"] == 24.0

    results = client.get(f"/api/runs/{run_id}/assay-results", headers=headers).json()
    assert results["total"] == 3
    assert all(r["run_id"] == run_id for r in results["assay_results"])

    # Both S-1 analytes link to the single S-1 sample.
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
    assert (glucose_s1["metadata"] or {}).get("deviation_note") == "late draw"

    do_s1 = next(r for r in s1_results if r["metric_code"] == "do")
    assert do_s1["value_numeric"] == 80.0
    assert do_s1["unit_symbol"] == "%"
    assert do_s1["quality"] == "suspect"

    s2 = sample_by_code["S-2"]
    s2_results = [r for r in results["assay_results"] if r["sample_id"] == s2["id"]]
    assert len(s2_results) == 1
    assert s2_results[0]["value_numeric"] == 3.1
    assert s2_results[0]["dilution_factor"] == 2.0

    # Each ingested sample and result is CREATE-audited under the worker actor.
    sample_ids = [s["id"] for s in samples["samples"]]
    result_ids = [r["id"] for r in results["assay_results"]]
    with SessionLocal() as db:
        assert db.get(Run, run_id).data_revision == 1
        sample_audits = (
            db.query(AuditLog)
            .filter(AuditLog.target_type == "sample", AuditLog.target_id.in_(sample_ids))
            .all()
        )
        result_audits = (
            db.query(AuditLog)
            .filter(AuditLog.target_type == "assay_result", AuditLog.target_id.in_(result_ids))
            .all()
        )
    assert len(sample_audits) == 2
    assert len(result_audits) == 3
    assert all(str(audit.action) == "create" for audit in sample_audits + result_audits)


@pytest.mark.integration
def test_assay_upload_partial_failure_is_atomic(
    requires_postgres, client, monkeypatch, tmp_path
):
    """A later unknown analyte must roll back earlier valid rows and fail the job."""
    from app.api.endpoints import upload as upload_endpoint
    from app.db.database import SessionLocal
    from app.models.domain import AssayResult, DataSource, IngestionJob, Sample

    api_key = "test-assay-atomic-key"
    _set_api_key(monkeypatch, api_key)
    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    tmp_path.mkdir(exist_ok=True)

    run_id = _create_run("assay-atomic-run")
    # Row 1 is valid and would create S-1; row 2 references an unknown analyte.
    csv_content = (
        "sample_code,sample_time_hours,analyte,value,unit\n"
        "S-1,8,glucose,4.2,g/L\n"
        "S-2,24,not_a_real_metric,3.1,g/L\n"
    )

    response = _post_assay_upload(client, api_key, "assay-atomic.csv", csv_content, run_id)
    assert response.status_code == 202, response.text
    payload = response.json()
    with SessionLocal() as db:
        with pytest.raises(AssayRowResolutionError, match="unknown analyte"):
            IngestionWorker(db, heartbeat_session_factory=None).run_once()

    detail = client.get(
        f"/api/ingestions/{payload['job_id']}",
        headers={"X-Api-Key": api_key},
    )
    assert detail.status_code == 200, detail.text
    assert detail.json()["status"] == "dead_letter"
    assert detail.json()["safe_error_message"] == (
        "Ingestion could not be completed. Retry later or contact an administrator."
    )

    with SessionLocal() as db:
        assert db.query(Sample).filter(Sample.run_id == run_id).count() == 0
        assert db.query(AssayResult).filter(AssayResult.run_id == run_id).count() == 0
        data_source = db.query(DataSource).filter(DataSource.run_id == run_id).first()
        assert data_source is not None
        job = (
            db.query(IngestionJob)
            .filter(IngestionJob.data_source_id == data_source.id)
            .first()
        )
        assert job is not None
        assert job.status == "dead_letter"
        assert job.failure_kind == "permanent"
        assert db.get(Run, run_id).data_revision == 0
        assert "unknown analyte" in (job.error_message or "")
