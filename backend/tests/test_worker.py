"""The ingestion worker runs a claimed generation through the pipeline and records its outcome."""

from datetime import datetime, timezone
from typing import ClassVar, cast
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import LEGACY_QUARANTINE_ID
from app.models.domain import DataSource, IngestionJob, Job, Run
from app.services.audit_context import AuditContext
from app.services.curation_errors import CurationValidationError
from app.services.ingestion_pipeline import IngestionPipeline
from app.services.initiating_authority import host_operator
from app.workers import job_queue
from app.workers.ingestion import (
    INGESTION_KIND,
    IngestionWorker,
    enqueue_ingestion_job,
    enqueue_reprocess_job,
)
from tests.ingestion_job_fixtures import make_ingestion_job_due

pytestmark = pytest.mark.integration


class _RecordingPipeline:
    calls: ClassVar[list] = []
    fail = False

    def __init__(self, db, **kwargs):
        self.db = db

    def _complete(self, name: str, kwargs: dict) -> IngestionJob:
        self.calls.append((name, kwargs))
        if self.fail:
            raise RuntimeError(f"{name} boom")
        job = kwargs["job"]
        job.actor = kwargs["actor"]
        job.status = "completed"
        job.completed_at = datetime.now(timezone.utc)
        return job

    def run(self, **kwargs):
        return self._complete("run", kwargs)

    def reprocess(self, **kwargs):
        return self._complete("reprocess", kwargs)


class _BuggyPipeline(_RecordingPipeline):
    """Stands in for a defect in pipeline code, not a defect in the file."""

    def run(self, **kwargs):
        raise KeyError("variables")


@pytest.fixture(autouse=True)
def _reset_pipeline():
    _RecordingPipeline.calls = []
    _RecordingPipeline.fail = False


@pytest.fixture
def engine(guarded_database):
    engine = create_engine(guarded_database.database_url)
    yield engine
    engine.dispose()


def _source(db: Session) -> tuple[str, str]:
    run = Run(id=uuid4(), workspace_id=LEGACY_QUARANTINE_ID, name="worker", status="draft")
    db.add(run)
    db.flush()
    source = DataSource(
        id=uuid4(), workspace_id=LEGACY_QUARANTINE_ID, run_id=run.id, source_type="csv_upload"
    )
    db.add(source)
    db.flush()
    return str(run.id), str(source.id)


def _queue_ingest(engine) -> IngestionJob:
    with Session(engine) as db:
        run_id, source_id = _source(db)
        job = enqueue_ingestion_job(
            db,
            host_operator("upload-user", LEGACY_QUARANTINE_ID),
            file_path="/tmp/source.csv",
            data_source_id=source_id,
            run_id=run_id,
            timezone_name="UTC",
            actor="upload-user",
        )
        db.commit()
        db.refresh(job)
        db.expunge(job)
        return job


def _queue_reprocess(engine, actor: str = "curator", **generation) -> IngestionJob:
    with Session(engine) as db:
        _, source_id = _source(db)
        job = enqueue_reprocess_job(
            db,
            host_operator(actor, LEGACY_QUARANTINE_ID),
            data_source_id=source_id,
            actor=actor,
        )
        db.flush()
        if "kind" in generation:
            assert job.step_details is not None
            details = dict(job.step_details)
            job.step_details = {
                **details,
                "worker": {**details["worker"], "kind": generation["kind"]},
            }
        if "error_detail" in generation:
            job.error_detail = generation["error_detail"]
        db.commit()
        db.refresh(job)
        db.expunge(job)
        return job


def _stored(engine, job_id) -> tuple[IngestionJob, Job]:
    with Session(engine) as db:
        generation, job = db.get_one(IngestionJob, job_id), db.get_one(Job, job_id)
        db.expunge_all()
        return generation, job


def _run(engine, pipeline=_RecordingPipeline, **kwargs):
    with Session(engine) as db:
        return IngestionWorker(db, pipeline_cls=cast(type[IngestionPipeline], pipeline)).run_once(
            **kwargs
        )


def test_worker_claims_and_runs_queued_ingestion_job(engine):
    queued = _queue_ingest(engine)

    result = _run(engine, actor="worker")

    assert result.id == queued.id
    assert [name for name, _ in _RecordingPipeline.calls] == ["run"]
    assert _RecordingPipeline.calls[0][1]["file_path"] == "/tmp/source.csv"
    generation, job = _stored(engine, queued.id)
    assert (generation.status, generation.job_attempt) == ("completed", 1)
    assert (job.state, job.attempt_count, job.lease_token) == ("succeeded", 1, None)


def test_worker_claims_and_runs_queued_reprocess_job(engine):
    queued = _queue_reprocess(engine)

    _run(engine, actor="worker")

    assert [name for name, _ in _RecordingPipeline.calls] == ["reprocess"]
    assert _stored(engine, queued.id)[0].status == "completed"


def test_worker_preserves_the_queued_actor(engine):
    queued = _queue_reprocess(engine, actor="curator@example.com")

    _run(engine)

    assert _RecordingPipeline.calls[0][1]["actor"] == "curator@example.com"
    assert _stored(engine, queued.id)[0].actor == "curator@example.com"


def test_worker_passes_a_supplied_audit_context_to_the_pipeline(engine):
    _queue_reprocess(engine)
    ctx = AuditContext(actor_name="curator", source="api", request_id="request-1")

    _run(engine, ctx=ctx)

    assert _RecordingPipeline.calls[0][1]["ctx"] is ctx


def test_worker_records_structured_failure_detail(engine):
    queued = _queue_ingest(engine)
    _RecordingPipeline.fail = True

    with pytest.raises(RuntimeError, match="run boom"):
        _run(engine, actor="worker")

    generation, job = _stored(engine, queued.id)
    assert (generation.status, generation.failure_kind) == ("pending", "transient")
    assert (generation.job_attempt, generation.last_error_type) == (1, "RuntimeError")
    assert generation.error_detail == {
        "code": "ingestion_worker_failed",
        "step": "claimed",
        "message": "run boom",
        "worker_failure": {
            "code": "ingestion_worker_failed",
            "error_type": "RuntimeError",
            "message": "run boom",
            "job_id": str(queued.id),
            "data_source_id": str(queued.data_source_id),
            "attempt": 1,
        },
    }
    assert job.state == "queued"
    assert generation.last_error_at is not None
    assert job.run_after > generation.last_error_at


def test_a_bug_is_retried_to_the_ceiling_then_exhausted(engine):
    queued = _queue_ingest(engine)

    for attempt in range(1, 6):
        with pytest.raises(KeyError):
            _run(engine, pipeline=_BuggyPipeline, actor="worker")
        generation, job = _stored(engine, queued.id)
        assert generation.job_attempt == attempt
        if attempt < 5:
            assert (generation.status, generation.failure_kind) == ("pending", "transient")
            make_ingestion_job_due(engine, queued.id)

    assert (generation.status, generation.failure_kind) == ("dead_letter", "exhausted")
    assert generation.error_detail is not None
    assert generation.error_detail["code"] == "ingestion_worker_failed"
    assert job.state == "failed"


def test_worker_records_payload_parse_failure_detail(engine):
    queued = _queue_reprocess(engine, kind="nonsense")

    with pytest.raises(CurationValidationError, match="unsupported worker kind"):
        _run(engine)

    generation, job = _stored(engine, queued.id)
    assert (generation.status, generation.failure_kind) == ("dead_letter", "permanent")
    assert (generation.job_attempt, generation.last_error_type) == (1, "WorkerPayloadError")
    message = f"Ingestion job {queued.id} has unsupported worker kind 'nonsense'"
    assert generation.error_detail == {
        "code": "invalid_worker_payload",
        "step": "claimed",
        "message": message,
        "worker_failure": {
            "code": "invalid_worker_payload",
            "error_type": "WorkerPayloadError",
            "message": message,
            "job_id": str(queued.id),
            "data_source_id": str(queued.data_source_id),
            "attempt": 1,
        },
    }
    assert job.state == "failed"


def test_a_job_whose_workspace_snapshot_names_another_workspace_is_refused(engine):
    with Session(engine) as db:
        _, source_id = _source(db)
        db.add(
            IngestionJob(
                id=uuid4(),
                data_source_id=source_id,
                status="pending",
                current_step="queued",
                step_details={"worker": {"kind": "reprocess", "workspace_id": str(uuid4())}},
                actor="curator",
            )
        )

        with pytest.raises(ProgrammingError, match="workspace snapshot does not match source"):
            db.flush()


def test_a_previous_attempts_code_does_not_decide_this_attempt(engine):
    # A transient predecessor. The claim clears it, so this attempt cannot fail
    # before its first step and be auto-retried under that code's policy (#661).
    queued = _queue_reprocess(
        engine,
        kind="not_a_kind",
        error_detail={
            "code": "source_read_failed",
            "step": "intake",
            "message": "The retained source file could not be read.",
        },
    )

    with pytest.raises(CurationValidationError, match="unsupported worker kind"):
        _run(engine, actor="worker")

    generation, _ = _stored(engine, queued.id)
    assert (generation.status, generation.failure_kind) == ("dead_letter", "permanent")
    assert generation.error_detail is not None
    assert generation.error_detail["code"] == "invalid_worker_payload"


def test_a_second_worker_finds_nothing_while_a_claim_holds_the_job(engine):
    queued = _queue_reprocess(engine)
    with Session(engine) as db:
        claim = job_queue.claim(db, INGESTION_KIND, owner="worker-a")
        db.commit()
    assert claim is not None and claim.job_id == queued.id

    assert _run(engine) is None
    assert _stored(engine, queued.id)[1].lease_owner == "worker-a"


def test_publication_commits_under_the_science_transactions_timeouts(guarded_database):
    science = create_engine(
        guarded_database.database_url,
        connect_args={"options": "-c statement_timeout=600000 -c lock_timeout=45000"},
    )
    committed = []

    @event.listens_for(science, "commit")
    def observe(connection):
        state, statement, lock = connection.exec_driver_sql(
            "SELECT (SELECT state FROM jobs),"
            " current_setting('statement_timeout'), current_setting('lock_timeout')"
        ).one()
        committed.append((state, statement, lock))

    try:
        queued = _queue_ingest(science)
        assert _run(science).id == queued.id
    finally:
        science.dispose()
    assert committed[-1] == ("succeeded", "10min", "45s")
