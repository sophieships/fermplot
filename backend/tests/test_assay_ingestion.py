"""Tests for the CSV assay ingestion path (worker routing, pipeline, and DB round-trip)."""

import builtins
import hashlib
import io
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar, cast
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import LEGACY_QUARANTINE_ID
from app.models.domain import DataSource, IngestionJob, Run
from app.services import ingestion_pipeline
from app.services.audit_context import AuditContext
from app.services.ingestion_pipeline import (
    AssayRowResolutionError,
    CodedIngestionInputError,
    IngestionPipeline,
)
from app.services.initiating_authority import host_operator
from app.services.scientific_eligibility import UnitFingerprints
from app.services.unit_resolution import UnitResolver
from app.workers.ingestion import IngestionWorker, enqueue_assay_ingestion_job
from tests.unit_resolution_support import (
    create_run,
    keyed,
    register_ingest_principal,
)


class _AnyMetricFingerprints(UnitFingerprints):
    def __missing__(self, _metric_id: str) -> str:
        return "0" * 64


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


def _fake_creators(monkeypatch):
    created_samples: list = []
    created_results: list = []

    def fake_create_sample(db, *, run_id, sample_code, **kwargs):
        created_samples.append((sample_code, kwargs))
        return SimpleNamespace(id=uuid4(), run_id=run_id, sample_code=sample_code)

    def fake_create_assay_result(db, *, sample, metric, unit, **kwargs):
        created_results.append((sample.sample_code, metric.code, unit.symbol, kwargs))
        return SimpleNamespace(id=uuid4())

    monkeypatch.setattr(
        ingestion_pipeline,
        "unit_evidence_fingerprints",
        lambda _db: _AnyMetricFingerprints(),
    )
    monkeypatch.setattr(ingestion_pipeline, "create_sample", fake_create_sample)
    monkeypatch.setattr(ingestion_pipeline, "create_assay_result", fake_create_assay_result)
    monkeypatch.setattr(
        ingestion_pipeline,
        "ensure_source_segment",
        lambda *_args, **_kwargs: SimpleNamespace(id=uuid4(), acquisition_id=uuid4()),
    )
    return created_samples, created_results


def test_step_assay_ingest_groups_samples_and_creates_results(monkeypatch, write_csv):
    path = write_csv(
        "sample_code,sample_time_hours,analyte,value,unit,method,preparation,"
        "dilution_factor,deviation_note\n"
        "S-1,8,glucose,4.2,g/L,HPLC,filtered,5,late draw\n"
        "S-1,8,lactate,1.1,g/L,,,,\n"
        "S-2,24,glucose,3.0,g/L,,,,\n"
    )
    unit = SimpleNamespace(id=uuid4(), symbol="g/L")
    glucose = SimpleNamespace(
        id=uuid4(), code="glucose", current_version=2, default_unit_id=unit.id
    )
    lactate = SimpleNamespace(
        id=uuid4(), code="lactate", current_version=1, default_unit_id=unit.id
    )

    pipeline = IngestionPipeline(MagicMock())
    pipeline._db.query.return_value.filter.return_value.one_or_none.return_value = None
    monkeypatch.setattr(
        pipeline,
        "_resolve_assay_lookups",
        lambda rows: ({"glucose": glucose, "lactate": lactate}, UnitResolver([unit])),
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
    assert first_kwargs["result_metadata"] == {
        "deviation_note": "late draw",
        "source_row_number": 2,
        "source_field": "value",
    }


def test_step_assay_ingest_coalesces_compatible_sample_metadata(monkeypatch, write_csv):
    path = write_csv(
        "sample_code,sample_name,sample_time_hours,sample_timestamp,phase_label,"
        "analyte,value,unit\n"
        "S-1,,8,,,glucose,4.2,g/L\n"
        "S-1,Enriched,,2025-01-01T02:00:00-06:00,Production,lactate,1.1,g/L\n"
        "S-1,Enriched,8,2025-01-01T08:00:00Z,Production,ethanol,0.2,g/L\n"
    )
    unit = SimpleNamespace(id=uuid4(), symbol="g/L")
    metrics = {
        code: SimpleNamespace(id=uuid4(), code=code, current_version=1, default_unit_id=unit.id)
        for code in ("glucose", "lactate", "ethanol")
    }
    pipeline = IngestionPipeline(MagicMock())
    pipeline._db.query.return_value.filter.return_value.one_or_none.return_value = None
    pipeline._db.execute.return_value.one.return_value = SimpleNamespace(
        origin_ts_utc=None, origin_kind=None
    )
    monkeypatch.setattr(
        pipeline,
        "_resolve_assay_lookups",
        lambda rows: (metrics, UnitResolver([unit])),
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


def test_step_assay_ingest_passes_timestamp_anchor_to_sample(monkeypatch, write_csv):
    path = write_csv(
        "sample_code,sample_timestamp,analyte,value,unit\n"
        "S-1,2025-01-01T08:00:00Z,glucose,4.2,g/L\n"
    )
    unit = SimpleNamespace(id=uuid4(), symbol="g/L")
    glucose = SimpleNamespace(
        id=uuid4(), code="glucose", current_version=1, default_unit_id=unit.id
    )
    pipeline = IngestionPipeline(MagicMock())
    pipeline._db.query.return_value.filter.return_value.one_or_none.return_value = None
    pipeline._db.execute.return_value.one.return_value = SimpleNamespace(
        origin_ts_utc=datetime(2025, 1, 1, tzinfo=timezone.utc), origin_kind="derived"
    )
    monkeypatch.setattr(
        pipeline,
        "_resolve_assay_lookups",
        lambda rows: ({"glucose": glucose}, UnitResolver([unit])),
    )
    created_samples, _ = _fake_creators(monkeypatch)

    job = IngestionJob(id=uuid4(), data_source_id=uuid4(), status="running", step_details={})
    ctx = AuditContext(actor_name="worker", source="worker")
    pipeline._step_assay_ingest(job, path, str(uuid4()), "America/Chicago", str(uuid4()), ctx)

    assert len(created_samples) == 1
    _, kwargs = created_samples[0]
    assert kwargs["sample_ts_utc"] is not None
    assert kwargs["sample_ts_raw"] == "2025-01-01T08:00:00Z"
    assert kwargs["sample_time_hours"] == 8.0
    assert kwargs["timezone"] is None
    assert kwargs["time_source"] == "export"
    assert kwargs["source_type"] == "csv_upload"


def test_step_assay_ingest_hours_anchor_omits_timezone(monkeypatch, write_csv):
    path = write_csv("sample_code,sample_time_hours,analyte,value,unit\nS-1,8,glucose,4.2,g/L\n")
    unit = SimpleNamespace(id=uuid4(), symbol="g/L")
    glucose = SimpleNamespace(
        id=uuid4(), code="glucose", current_version=1, default_unit_id=unit.id
    )
    pipeline = IngestionPipeline(MagicMock())
    pipeline._db.query.return_value.filter.return_value.one_or_none.return_value = None
    monkeypatch.setattr(
        pipeline,
        "_resolve_assay_lookups",
        lambda rows: ({"glucose": glucose}, UnitResolver([unit])),
    )
    created_samples, _ = _fake_creators(monkeypatch)

    job = IngestionJob(id=uuid4(), data_source_id=uuid4(), status="running", step_details={})
    ctx = AuditContext(actor_name="worker", source="worker")
    pipeline._step_assay_ingest(job, path, str(uuid4()), "America/Chicago", str(uuid4()), ctx)

    _, kwargs = created_samples[0]
    assert kwargs["sample_time_hours"] == 8.0
    assert kwargs["sample_ts_utc"] is None
    assert kwargs["timezone"] is None


def test_step_assay_ingest_unknown_analyte_fails_job(monkeypatch, write_csv):
    path = write_csv("sample_code,sample_time_hours,analyte,value,unit\nS-1,8,mystery,4.2,g/L\n")
    unit = SimpleNamespace(id=uuid4(), symbol="g/L")
    pipeline = IngestionPipeline(MagicMock())
    pipeline._db.query.return_value.filter.return_value.one_or_none.return_value = None
    monkeypatch.setattr(pipeline, "_resolve_assay_lookups", lambda rows: ({}, UnitResolver([unit])))
    _fake_creators(monkeypatch)

    job = IngestionJob(id=uuid4(), data_source_id=uuid4(), status="running", step_details={})
    ctx = AuditContext(actor_name="worker", source="worker")

    with pytest.raises(AssayRowResolutionError, match="unknown analyte"):
        pipeline._step_assay_ingest(job, path, str(uuid4()), "UTC", str(uuid4()), ctx)

    assert job.error_detail["code"] == "unknown_analyte"
    assert job.error_detail["analyte"] == "mystery"


def test_step_assay_ingest_unknown_unit_fails_job(monkeypatch, write_csv):
    path = write_csv(
        "sample_code,sample_time_hours,analyte,value,unit\nS-1,8,glucose,4.2,furlongs\n"
    )
    glucose = SimpleNamespace(id=uuid4(), code="glucose", current_version=1, default_unit_id=None)
    pipeline = IngestionPipeline(MagicMock())
    pipeline._db.query.return_value.filter.return_value.one_or_none.return_value = None
    monkeypatch.setattr(
        pipeline, "_resolve_assay_lookups", lambda rows: ({"glucose": glucose}, UnitResolver([]))
    )
    _fake_creators(monkeypatch)

    job = IngestionJob(id=uuid4(), data_source_id=uuid4(), status="running", step_details={})
    ctx = AuditContext(actor_name="worker", source="worker")

    with pytest.raises(AssayRowResolutionError, match="unknown unit"):
        pipeline._step_assay_ingest(job, path, str(uuid4()), "UTC", str(uuid4()), ctx)

    assert job.error_detail["code"] == "unknown_unit"
    assert job.error_detail["unit"] == "furlongs"


def test_step_assay_ingest_invalid_csv_fails_job(monkeypatch, write_csv):
    path = write_csv("sample_code,sample_time_hours,value,unit\nS-1,8,4.2,g/L\n")
    pipeline = IngestionPipeline(MagicMock())
    pipeline._db.query.return_value.filter.return_value.one_or_none.return_value = None
    _fake_creators(monkeypatch)

    job = IngestionJob(id=uuid4(), data_source_id=uuid4(), status="running", step_details={})
    ctx = AuditContext(actor_name="worker", source="worker")

    with pytest.raises(ValueError, match="Assay CSV parse failed"):
        pipeline._step_assay_ingest(job, path, str(uuid4()), "UTC", str(uuid4()), ctx)

    assert job.error_detail["code"] == "assay_csv_invalid"


def test_step_assay_ingest_opens_and_parses_retained_source_once(monkeypatch, write_csv):
    """Summary metadata is derived from the first parse, not a second read (#665)."""
    content = "sample_code,sample_time_hours,analyte,value,unit\nS-1,8,glucose,4.2,g/L\n"
    path = write_csv(content)
    expected_checksum = hashlib.sha256(content.encode()).hexdigest()
    unit = SimpleNamespace(id=uuid4(), symbol="g/L")
    glucose = SimpleNamespace(
        id=uuid4(), code="glucose", current_version=1, default_unit_id=unit.id
    )
    pipeline = IngestionPipeline(MagicMock())
    pipeline._db.query.return_value.filter.return_value.one_or_none.return_value = None
    monkeypatch.setattr(
        pipeline,
        "_resolve_assay_lookups",
        lambda rows: ({"glucose": glucose}, UnitResolver([unit])),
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


def test_replaced_assay_source_fails_with_stable_checksum_code(monkeypatch, write_csv):
    """A replacement between intake and parse is coded before row validation (#665)."""
    original = "sample_code,sample_time_hours,analyte,value,unit\nS-1,8,glucose,4.2,g/L\n"
    path = write_csv(original)
    expected_checksum = hashlib.sha256(original.encode()).hexdigest()
    Path(path).write_text(
        "sample_code,sample_time_hours,analyte,value,unit\nS-1,8,glucose,9.9,g/L\n",
        encoding="utf-8",
    )
    pipeline = IngestionPipeline(MagicMock())
    pipeline._db.query.return_value.filter.return_value.one_or_none.return_value = None
    _fake_creators(monkeypatch)
    job = IngestionJob(id=uuid4(), data_source_id=uuid4(), status="running", step_details={})
    ctx = AuditContext(actor_name="worker", source="worker")
    source_id = str(uuid4())

    with pytest.raises(CodedIngestionInputError) as caught:
        pipeline._step_assay_ingest(
            job,
            path,
            str(uuid4()),
            "UTC",
            source_id,
            ctx,
            expected_checksum=expected_checksum,
        )

    assert caught.value.code == "source_checksum_mismatch"
    assert job.error_detail["code"] == "source_checksum_mismatch"
    assert job.error_detail["data_source_id"] == source_id
    assert job.error_detail["expected_checksum"] == expected_checksum
    assert job.error_detail["actual_checksum"] != expected_checksum


def _set_api_key(monkeypatch, api_key: str) -> None:
    import hashlib

    monkeypatch.setenv("API_KEY_HASH", hashlib.sha256(api_key.encode()).hexdigest())
    register_ingest_principal(api_key)


def _post_assay_upload(client, api_key, filename, csv_content, run_id):
    files = {"file": (filename, io.BytesIO(csv_content.encode("utf-8")), "text/csv")}
    return client.post(
        "/api/upload",
        data={"timezone": "UTC", "run_id": run_id, "file_kind": "assay"},
        files=files,
        headers=keyed({"X-Api-Key": api_key}),
    )


@pytest.mark.integration
def test_assay_upload_creates_linked_samples_and_results(
    requires_postgres, client, monkeypatch, tmp_path
):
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

    run_id = create_run("assay-roundtrip-run")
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

    created_ids = [s["id"] for s in samples["samples"]] + [
        r["id"] for r in results["assay_results"]
    ]
    with SessionLocal() as db:
        assert db.get(Run, run_id).data_revision == 1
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


@pytest.mark.integration
def test_assay_upload_partial_failure_is_atomic(requires_postgres, client, monkeypatch, tmp_path):
    from app.api.endpoints import upload as upload_endpoint
    from app.db.database import SessionLocal
    from app.models.domain import (
        AssayResult,
        IngestionJob,
        Sample,
        UploadedFile,
    )

    api_key = "test-assay-atomic-key"
    _set_api_key(monkeypatch, api_key)
    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    tmp_path.mkdir(exist_ok=True)

    run_id = create_run("assay-atomic-run")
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
        assert db.get(Run, run_id).data_revision == 0
        assert "unknown analyte" in (job.error_message or "")
        assert job.error_detail["code"] == "unknown_analyte"
        assert job.error_detail["step"] == "assay_ingest"
        uploaded_file = db.get(UploadedFile, data_source.uploaded_file_id)
        assert uploaded_file is not None
        assert uploaded_file.status == "failed"


@pytest.mark.integration
def test_unknown_unit_dead_letters_and_a_catalog_alias_makes_the_retry_succeed(
    requires_postgres, client, monkeypatch, tmp_path
):
    """#661."""
    from app.api.endpoints import upload as upload_endpoint
    from app.db.database import SessionLocal
    from app.models.domain import AssayResult, Unit, UnitAlias, UploadedFile

    api_key = "test-assay-catalog-retry-key"
    _set_api_key(monkeypatch, api_key)
    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    tmp_path.mkdir(exist_ok=True)

    run_id = create_run("assay-catalog-retry-run")
    csv_content = (
        "sample_code,sample_time_hours,analyte,value,unit\nS-1,8,glucose,4.2,gramsPerLitre\n"
    )
    response = _post_assay_upload(client, api_key, "assay-catalog-retry.csv", csv_content, run_id)
    assert response.status_code == 202, response.text
    job_id = response.json()["job_id"]

    with SessionLocal() as db:
        with pytest.raises(AssayRowResolutionError, match="unknown unit"):
            IngestionWorker(db, heartbeat_session_factory=None).run_once()

    detail = client.get(f"/api/ingestions/{job_id}", headers={"X-Api-Key": api_key}).json()
    assert detail["status"] == "dead_letter"
    assert detail["error_code"] == "unknown_unit"
    assert detail["current_step"] == "assay_ingest"
    with SessionLocal() as db:
        data_source = db.query(DataSource).filter(DataSource.run_id == run_id).one()
        uploaded_file = db.get(UploadedFile, data_source.uploaded_file_id)
        assert uploaded_file.status == "failed"
        gram_per_litre = db.query(Unit).filter(Unit.symbol == "g/L").one()
        db.add(UnitAlias(unit_id=gram_per_litre.id, alias="gramsPerLitre"))
        db.commit()

    accepted = client.post(f"/api/ingestions/{job_id}/retry", headers=keyed({"X-Api-Key": api_key}))
    assert accepted.status_code == 202, accepted.text
    assert accepted.json()["status"] == "pending"

    with SessionLocal() as db:
        assert IngestionWorker(db, heartbeat_session_factory=None).run_once() is not None

    detail = client.get(f"/api/ingestions/{job_id}", headers={"X-Api-Key": api_key}).json()
    assert detail["status"] == "completed"
    with SessionLocal() as db:
        assert db.query(AssayResult).filter(AssayResult.run_id == run_id).count() == 1
        data_source = db.query(DataSource).filter(DataSource.run_id == run_id).one()
        assert db.get(UploadedFile, data_source.uploaded_file_id).status == "completed"


@pytest.mark.integration
def test_timestamp_only_csv_projects_new_and_reconciled_samples(
    requires_postgres, client, monkeypatch, tmp_path
):
    from app.api.endpoints import upload as upload_endpoint
    from app.db.database import SessionLocal
    from app.models.domain import AuditLog, Sample

    api_key = "timestamp-assay-projection"
    _set_api_key(monkeypatch, api_key)
    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    run_id = create_run("timestamp CSV reconciliation")
    with SessionLocal() as db:
        run = db.get(Run, run_id)
        run.origin_ts_utc = datetime(2025, 1, 1, tzinfo=timezone.utc)
        run.origin_kind = "declared"
        db.add(Sample(run_id=run.id, sample_code="existing"))
        db.commit()
    response = _post_assay_upload(
        client,
        api_key,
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
        assert db.get(Run, run_id).data_revision == 1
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

    from app.api.endpoints import upload as upload_endpoint
    from app.db.database import SessionLocal
    from app.models.domain import AssayResult, Sample

    api_key = "assay-generation-audit-required"
    _set_api_key(monkeypatch, api_key)
    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    run_id = create_run("assay generation audit refused")
    response = _post_assay_upload(
        client,
        api_key,
        "audit-refused.csv",
        "sample_code,sample_time_hours,analyte,value,unit\nS-1,8,glucose,4.2,g/L\n",
        run_id,
    )
    assert response.status_code == 202, response.text
    request.getfixturevalue("rejecting_audit")
    monkeypatch.setenv("AUDIT_STRICT", "false")

    with SessionLocal() as db:
        with pytest.raises(DBAPIError, match="forced audit failure"):
            IngestionWorker(db, heartbeat_session_factory=None).run_once()

    with SessionLocal() as db:
        assert db.query(Sample).filter(Sample.run_id == run_id).count() == 0
        assert db.query(AssayResult).filter(AssayResult.run_id == run_id).count() == 0
        assert db.get(Run, run_id).data_revision == 0
        assert db.get(IngestionJob, response.json()["job_id"]).status != "completed"
