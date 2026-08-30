"""Every reprocess entry point refuses an assay source (#644).

Reprocess runs the time-series pipeline. On an assay file that pipeline parses
zero rows, reports success, and supersedes the generation that owns the samples
and assay results — the data disappears from the product while every status says
the job worked. Until reprocess can run the assay pipeline, the refusal is the
behavior under test: the HTTP entry points, the worker (for jobs queued before
the endpoints could refuse), and the operator sweep that selected empty sources.
"""

from __future__ import annotations

import hashlib
import inspect
import io
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException, Response
from starlette.datastructures import Headers, UploadFile

from app.api.endpoints import upload as upload_endpoint
from app.api.endpoints.ingestion import reprocess_data_source
from app.models.domain import DataSource, IngestionJob, Run, UploadedFile
from app.schemas.auth import Principal
from app.services.source_kinds import (
    ASSAY_REPROCESS_UNSUPPORTED,
    AssayReprocessUnsupportedError,
)
from app.workers.ingestion import IngestionWorker, enqueue_reprocess_job

TIMESERIES_CSV = b"Time (h),OD 600\n0,0.1\n"


def _principal() -> Principal:
    return Principal(
        id=uuid4(),
        display_name="test-actor",
        principal_type="service",
        roles=["admin"],
    )


class _Query:
    """A query that finds no active job, so only the kind guard can refuse."""

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def first(self):
        return None


class _FakeDB:
    def __init__(self, objects: dict | None = None):
        self.objects = objects or {}
        self.added: list = []
        self.committed = False
        self.rolled_back = False

    def get(self, model, identifier):
        return self.objects.get((model, str(identifier)))

    def add(self, obj):
        self.added.append(obj)

    def query(self, model):
        return _Query()

    def flush(self):
        for obj in self.added:
            if getattr(obj, "id", None) is None:
                obj.id = uuid4()
            if getattr(obj, "created_at", None) is None:
                obj.created_at = datetime.now(timezone.utc)

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True


def _source(kind: str, run_id) -> DataSource:
    return DataSource(
        id=uuid4(),
        run_id=run_id,
        source_type="csv_upload",
        source_kind=kind,
        source_name="source.csv",
        checksum=hashlib.sha256(TIMESERIES_CSV).hexdigest(),
    )


def _call_reprocess(data_source: DataSource, db: _FakeDB):
    handler = inspect.unwrap(reprocess_data_source)
    return handler(
        request=SimpleNamespace(),
        data_source_id=str(data_source.id),
        actor=_principal(),
        db=db,
    )


def test_direct_reprocess_of_an_assay_source_is_refused_with_the_shared_code():
    run = Run(id=uuid4(), name="Assay run", data_revision=0)
    data_source = _source("assay", run.id)
    db = _FakeDB({(DataSource, str(data_source.id)): data_source, (Run, str(run.id)): run})

    with pytest.raises(HTTPException) as refused:
        _call_reprocess(data_source, db)

    assert refused.value.status_code == 409
    assert refused.value.detail["code"] == ASSAY_REPROCESS_UNSUPPORTED
    assert refused.value.detail["data_source_id"] == str(data_source.id)
    assert "#644" in refused.value.detail["message"]
    assert not [obj for obj in db.added if isinstance(obj, IngestionJob)]


def test_direct_reprocess_of_a_timeseries_source_still_queues_a_job():
    run = Run(id=uuid4(), name="Timeseries run", data_revision=0)
    data_source = _source("timeseries", run.id)
    db = _FakeDB(
        {
            (DataSource, str(data_source.id)): data_source,
            (Run, str(run.id)): run,
        }
    )

    accepted = _call_reprocess(data_source, db)

    assert accepted.status == "pending"
    queued = next(obj for obj in db.added if isinstance(obj, IngestionJob))
    assert queued.step_details["worker"]["kind"] == "reprocess"


def _call_forced_duplicate_upload(db, monkeypatch, tmp_path, data_source, run):
    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    monkeypatch.setattr(upload_endpoint, "_validate_mime_type", lambda file: None)
    monkeypatch.setattr(upload_endpoint, "validate_iana_timezone", lambda timezone: None)
    monkeypatch.setattr(upload_endpoint, "log_event", lambda *args, **kwargs: True)
    monkeypatch.setattr(upload_endpoint, "_get_run_or_404", lambda db, run_id: run)
    monkeypatch.setattr(upload_endpoint, "_find_duplicate_datasource", lambda *args: data_source)

    handler = inspect.unwrap(upload_endpoint.upload_file)
    return handler(
        request=SimpleNamespace(),
        response=Response(),
        file=UploadFile(
            filename="duplicate.csv",
            file=io.BytesIO(TIMESERIES_CSV),
            size=len(TIMESERIES_CSV),
            headers=Headers({"content-type": "text/csv"}),
        ),
        run_id=str(run.id),
        force_reprocess=True,
        timezone="UTC",
        file_kind="timeseries",
        actor=_principal(),
        db=db,
    )


def test_forced_duplicate_upload_onto_an_assay_source_is_refused(monkeypatch, tmp_path):
    run = Run(id=uuid4(), name="Assay run", status="completed", timezone="UTC")
    data_source = _source("assay", run.id)
    db = _FakeDB({(DataSource, str(data_source.id)): data_source, (Run, str(run.id)): run})

    with pytest.raises(HTTPException) as refused:
        _call_forced_duplicate_upload(db, monkeypatch, tmp_path, data_source, run)

    assert refused.value.status_code == 409
    assert refused.value.detail["code"] == ASSAY_REPROCESS_UNSUPPORTED
    # No generation was created and no upload state was written for it.
    assert not db.added
    assert db.rolled_back is True
    assert db.committed is False


def test_forced_duplicate_upload_onto_a_timeseries_source_still_queues_a_job(
    monkeypatch, tmp_path
):
    run = Run(id=uuid4(), name="Timeseries run", status="completed", timezone="UTC")
    data_source = _source("timeseries", run.id)
    uploaded = UploadedFile(id=uuid4(), filename="duplicate.csv", status="completed")
    data_source.uploaded_file_id = uploaded.id
    db = _FakeDB(
        {
            (DataSource, str(data_source.id)): data_source,
            (Run, str(run.id)): run,
            (UploadedFile, str(uploaded.id)): uploaded,
        }
    )

    accepted = _call_forced_duplicate_upload(db, monkeypatch, tmp_path, data_source, run)

    assert accepted.is_duplicate is True
    queued = next(obj for obj in db.added if isinstance(obj, IngestionJob))
    assert queued.step_details["worker"]["kind"] == "reprocess"


class _WorkerFakeQuery:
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

    def all(self):
        return []

    def update(self, values, *, synchronize_session=False):
        return 0


class _WorkerFakeDB:
    """Enough session for one worker attempt over one known data source."""

    def __init__(self, data_source: DataSource):
        self.jobs: list[IngestionJob] = []
        self.data_source = data_source
        self.commits = 0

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
            if job.available_at is None:
                job.available_at = datetime.now(timezone.utc)
            if job.max_attempts is None:
                job.max_attempts = 5
            if job.terminal_failure is None:
                job.terminal_failure = False

    def query(self, model):
        return _WorkerFakeQuery(self.jobs)

    def get(self, model, identifier):
        if model is DataSource and str(identifier) == str(self.data_source.id):
            return self.data_source
        if model is IngestionJob:
            return next((job for job in self.jobs if job.id == identifier), None)
        return None

    def commit(self):
        self.commits += 1

    def rollback(self):
        return None

    def close(self):
        return None


class _NeverCalledPipeline:
    def __init__(self, db):
        self.db = db

    def reprocess(self, **kwargs):
        raise AssertionError("the time-series pipeline ran on an assay source")


def test_worker_dead_letters_a_stale_assay_reprocess_job_without_running_the_pipeline():
    data_source = _source("assay", uuid4())
    db = _WorkerFakeDB(data_source)
    job = enqueue_reprocess_job(db, data_source_id=str(data_source.id), actor="curator")

    with pytest.raises(AssayReprocessUnsupportedError) as failed:
        IngestionWorker(db, pipeline_cls=_NeverCalledPipeline).run_once(actor="worker")

    assert "#644" in str(failed.value)
    assert job.status == "dead_letter"
    assert job.terminal_failure is True
    assert job.failure_kind == "permanent"
    assert job.error_detail["code"] == ASSAY_REPROCESS_UNSUPPORTED


ASSAY_CSV = (
    "sample_code,sample_time_hours,analyte,value,unit\n"
    "S-1,8,glucose,4.2,g/L\n"
    "S-2,24,glucose,3.1,g/L\n"
)


def _api_key(monkeypatch, api_key: str) -> dict[str, str]:
    monkeypatch.setenv("API_KEY_HASH", hashlib.sha256(api_key.encode()).hexdigest())
    return {"X-Api-Key": api_key}


def _ingest_assay_upload(client, headers, monkeypatch, tmp_path, run_name: str):
    """Upload and ingest one assay file, returning its run and data source ids."""
    from app.db.database import SessionLocal
    from app.db.seeds.workspaces import LEGACY_QUARANTINE_ID

    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    tmp_path.mkdir(exist_ok=True)
    with SessionLocal() as db:
        run = Run(
            workspace_id=LEGACY_QUARANTINE_ID,
            name=run_name,
            status="completed",
            timezone="UTC",
        )
        db.add(run)
        db.commit()
        run_id = str(run.id)

    response = client.post(
        "/api/upload",
        data={"timezone": "UTC", "run_id": run_id, "file_kind": "assay"},
        files={"file": ("assay.csv", io.BytesIO(ASSAY_CSV.encode()), "text/csv")},
        headers=headers,
    )
    assert response.status_code == 202, response.text
    accepted = response.json()
    with SessionLocal() as db:
        assert IngestionWorker(db, heartbeat_session_factory=None).run_once() is not None
    return run_id, accepted["data_source_id"], accepted["job_id"]


@pytest.mark.integration
def test_assay_source_keeps_its_kind_and_survives_a_stale_reprocess_job(
    requires_postgres, client, monkeypatch, tmp_path
):
    """The whole defense, end to end: kind persisted, endpoint refuses, worker refuses.

    The stale job stands for every reprocess queued before the endpoints could
    refuse one. Running it must not reach the time-series pipeline, so the
    completed assay generation stays canonical and keeps its samples and results.
    """
    from app.db.database import SessionLocal
    from app.models.domain import AssayResult, Sample

    headers = _api_key(monkeypatch, "test-assay-reprocess-guard-key")
    run_id, data_source_id, ingest_job_id = _ingest_assay_upload(
        client, headers, monkeypatch, tmp_path, "assay-reprocess-guard-run"
    )

    with SessionLocal() as db:
        assert db.get(DataSource, data_source_id).source_kind == "assay"
        samples_before = db.query(Sample).filter(Sample.run_id == run_id).count()
        results_before = db.query(AssayResult).filter(AssayResult.run_id == run_id).count()
    assert samples_before == 2
    assert results_before == 2

    refused = client.post(f"/api/ingestions/{data_source_id}/reprocess", headers=headers)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == ASSAY_REPROCESS_UNSUPPORTED

    # A job queued before the endpoint guard existed still reaches the worker.
    with SessionLocal() as db:
        stale = enqueue_reprocess_job(db, data_source_id=data_source_id, actor="operator")
        db.commit()
        stale_job_id = stale.id

    with SessionLocal() as db:
        with pytest.raises(AssayReprocessUnsupportedError):
            IngestionWorker(db, heartbeat_session_factory=None).run_once()

    with SessionLocal() as db:
        stale_job = db.get(IngestionJob, stale_job_id)
        assert stale_job.status == "dead_letter"
        assert stale_job.terminal_failure is True
        assert stale_job.error_detail["code"] == ASSAY_REPROCESS_UNSUPPORTED
        # The canonical generation and its rows are exactly as ingestion left them.
        assert db.get(IngestionJob, ingest_job_id).status == "completed"
        assert db.query(Sample).filter(Sample.run_id == run_id).count() == samples_before
        assert (
            db.query(AssayResult).filter(AssayResult.run_id == run_id).count()
            == results_before
        )


@pytest.mark.integration
def test_operator_sweep_skips_assay_sources(requires_postgres):
    """A healthy assay source has no normalized rows, so the sweep must not select it.

    The sweep selects on emptiness of ``measurements_normalized``, which is where an
    assay source's results never live. Both sources here are equally "empty"; only
    the time-series one is actually damaged.
    """
    from app.db.database import SessionLocal
    from app.db.reprocess_uploads import find_empty_data_sources
    from app.db.seeds.workspaces import LEGACY_QUARANTINE_ID

    with SessionLocal() as db:
        run = Run(
            workspace_id=LEGACY_QUARANTINE_ID,
            name="sweep-kind-run",
            status="completed",
            timezone="UTC",
        )
        db.add(run)
        db.flush()
        sources = {}
        for kind in ("assay", "timeseries"):
            source = DataSource(
                workspace_id=LEGACY_QUARANTINE_ID,
                run_id=run.id,
                source_type="csv_upload",
                source_kind=kind,
                source_name=f"{kind}.csv",
                ingested_at=datetime.now(timezone.utc),
            )
            db.add(source)
            db.flush()
            db.add(
                IngestionJob(
                    data_source_id=source.id,
                    status="completed",
                    current_step="curate",
                )
            )
            sources[kind] = str(source.id)
        db.commit()

        selected = {
            str(source.id) for source in find_empty_data_sources(db, LEGACY_QUARANTINE_ID)
        }

    assert sources["timeseries"] in selected
    assert sources["assay"] not in selected
