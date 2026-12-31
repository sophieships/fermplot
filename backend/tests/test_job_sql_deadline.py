"""A reaper cancel or termination at the SQL deadline fails the job; a later lock wait retries."""

from dataclasses import replace
from datetime import datetime, timedelta
from functools import partial
from uuid import UUID

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.attempt_policies import TERMINATE_GRACE_SECONDS
from app.core.clock import database_now
from app.db import database as database_module
from app.models.domain import Artifact, AuditLog, Experiment, Job
from app.services import retained_execution
from app.services.command_receipts import advisory_lock_key
from app.workers import artifact_control, job_queue, response_control
from app.workers.artifact_control import ARTIFACT_KIND
from app.workers.job_loop import KindLoop
from app.workers.job_queue import JobClaim, transact
from tests.artifact_fixtures import (
    _async_refresh,
    _created_artifact,
    _database_url,
    _timeseries_spec,
    claim_materialization,
)
from tests.artifact_fixtures import series_study as series_study
from tests.response_fixtures import (
    claim_response,
    database_clock,
    response_job_loop,
    started_thread,
    wait_until,
)
from tests.response_fixtures import responses as responses
from tests.response_fixtures import retained_study as retained_study

pytestmark = [pytest.mark.integration, pytest.mark.cold_start]

_READ_LOCK = text("SELECT pg_advisory_xact_lock(:key)").bindparams(
    key=advisory_lock_key("test-job-sql-deadline")
)


def _past_sql_deadline(backdate_row, engine, claim: JobClaim, overdue: timedelta) -> datetime:
    """Move the job's SQL deadline ``overdue`` into the past; lease and wall deadline stay live.

    The claim instant moves with it, since the deadline must stay after the claim.
    """
    now = database_clock(engine)
    age = claim.sql_deadline_at - now + overdue
    backdate_row("jobs", claim.job_id, age, "claimed_at", "sql_deadline_at")
    return now


def _blocked_read(sqlstates: list):
    """Return a read blocked by the test's advisory lock on the registered snapshot."""

    def read(db, *_args, **_kwargs):
        try:
            db.execute(_READ_LOCK)
        except DBAPIError as exc:
            sqlstates.append(exc.orig.sqlstate)
            raise

    return read


def _only_the_reaper_ends_scientific_reads(monkeypatch) -> None:
    """Keep the artifact snapshot's caps longer than the test's wait for the reaper."""
    monkeypatch.setattr(database_module, "SCIENTIFIC_LOCK_TIMEOUT_MS", 60_000)
    monkeypatch.setattr(database_module, "SCIENTIFIC_STATEMENT_TIMEOUT_MS", 60_000)
    monkeypatch.setattr(database_module, "SCIENTIFIC_READ_TIMEOUT_MS", 60_000)


def _job(engine, job_id: UUID) -> Job:
    with Session(engine) as db:
        return db.get_one(Job, job_id)


def _wait_for_blocked_read(engine, job_id: UUID) -> None:
    """Wait until the registered backend is blocked on the test's advisory lock."""

    def blocked() -> bool:
        pid = _job(engine, job_id).backend_pid
        if pid is None:
            return False
        with Session(engine) as db:
            wait = db.scalar(
                text("SELECT wait_event FROM pg_stat_activity WHERE pid = :pid"), {"pid": pid}
            )
        return wait == "advisory"

    wait_until(blocked)


def _reap_while_running(loop: KindLoop, engine, claim: JobClaim, overdue_by, monkeypatch) -> None:
    """Run ``claim`` on ``loop``, then backdate and reap it once its read is blocked."""

    def reap_claim(db: Session) -> int:
        # The reaper skips job rows locked by the watch's heartbeat.
        db.get_one(Job, claim.job_id, with_for_update=True)
        # A stall between backdating and reaping could otherwise turn a cancel into a terminate.
        with monkeypatch.context() as patch:
            patch.setattr(
                job_queue,
                "database_now",
                lambda session: now if session is db else database_now(session),
            )
            return job_queue.reap(db, running={claim.token})

    with Session(engine) as blocker:
        blocker.execute(_READ_LOCK)
        worker = started_thread(loop.run_claim, claim)
        try:
            _wait_for_blocked_read(engine, claim.job_id)
            now = overdue_by()
            assert transact(engine, reap_claim) == 0
            worker.join(30)
        finally:
            blocker.rollback()
            worker.join(30)
    assert not worker.is_alive()


def _outcome(engine, job_id: UUID) -> tuple:
    job = _job(engine, job_id)
    return job.state, job.error_code, job.attempt_count, job.backend_pid


def _settled(engine, job_id: UUID) -> list[tuple[str, str]]:
    """Return the state and claim outcome of each move the worker audited for the job."""
    with Session(engine) as db:
        moves = db.scalars(
            select(AuditLog.after_json)
            .where(AuditLog.actor == "job-worker", AuditLog.target_id == str(job_id))
            .order_by(AuditLog.id)
        ).all()
    return [(after["state"], after["attempt_outcome"]) for after in moves]


def _record_calls(monkeypatch, module, name: str) -> list[str]:
    """Record each call of ``module.name`` and return the record."""
    calls, original = [], getattr(module, name)

    def recorded(*args, **kwargs):
        calls.append(name)
        return original(*args, **kwargs)

    monkeypatch.setattr(module, name, recorded)
    return calls


def _artifact_loop(study) -> KindLoop:
    kind = replace(
        ARTIFACT_KIND,
        body=partial(artifact_control.run_attempt, database_url=_database_url(study.engine)),
    )
    return KindLoop(study.engine, kind, exit_process=lambda _code: None)


def _queued_materialization(study) -> UUID:
    artifact_id = _created_artifact(study, _timeseries_spec(study))
    accepted = _async_refresh(study, artifact_id)
    assert accepted.status_code == 202, accepted.text
    return artifact_id


@pytest.mark.parametrize(
    ("overdue", "sqlstate"),
    [(timedelta(seconds=1), "57014"), (timedelta(seconds=TERMINATE_GRACE_SECONDS + 1), "57P01")],
    ids=["cancelled", "terminated"],
)
def test_a_response_read_the_reaper_ends_past_the_sql_deadline_fails_on_its_first_attempt(
    retained_study, backdate_row, monkeypatch, overdue, sqlstate
):
    study = retained_study
    sqlstates = []
    monkeypatch.setattr(
        retained_execution,
        "RETAINED_BUDGET",
        replace(retained_execution.RETAINED_BUDGET, lock_ms=60_000),
    )
    monkeypatch.setattr(retained_execution, "_stream_scalar_snapshot", _blocked_read(sqlstates))
    claim = claim_response(study.engine)
    overdue_by = partial(_past_sql_deadline, backdate_row, study.engine, claim, overdue)

    _reap_while_running(
        response_job_loop(study.engine, study.root), study.engine, claim, overdue_by, monkeypatch
    )

    assert sqlstates == [sqlstate]
    assert _outcome(study.engine, claim.job_id) == ("failed", "sql_deadline_exceeded", 1, None)
    assert _settled(study.engine, claim.job_id) == [("failed", "sql_deadline_exceeded")]


def test_an_artifact_read_the_reaper_ends_past_the_sql_deadline_fails_on_its_first_attempt(
    series_study, backdate_row, monkeypatch
):
    study = series_study
    sqlstates = []
    artifacts = [_created_artifact(study, _timeseries_spec(study)) for _ in range(2)]
    _only_the_reaper_ends_scientific_reads(monkeypatch)
    monkeypatch.setattr(artifact_control, "prepare_artifact", _blocked_read(sqlstates))
    for artifact_id, overdue, sqlstate in (
        (artifacts[0], timedelta(seconds=1), "57014"),
        (artifacts[1], timedelta(seconds=TERMINATE_GRACE_SECONDS + 1), "57P01"),
    ):
        assert _async_refresh(study, artifact_id).status_code == 202
        sqlstates.clear()
        claim = claim_materialization(study.engine)
        overdue_by = partial(_past_sql_deadline, backdate_row, study.engine, claim, overdue)

        _reap_while_running(_artifact_loop(study), study.engine, claim, overdue_by, monkeypatch)

        assert sqlstates == [sqlstate]
        assert _outcome(study.engine, claim.job_id) == ("failed", "sql_deadline_exceeded", 1, None)
        assert _settled(study.engine, claim.job_id) == [("failed", "sql_deadline_exceeded")]


def test_a_lock_timeout_at_response_publication_past_the_sql_deadline_requeues(
    retained_study, backdate_row, monkeypatch
):
    study = retained_study
    published = _record_calls(monkeypatch, response_control, "begin_retained_publication")
    claim = claim_response(study.engine)
    _past_sql_deadline(backdate_row, study.engine, claim, timedelta(seconds=1))

    with Session(study.engine) as blocker:
        blocker.execute(
            select(Experiment.id)
            .where(Experiment.id == study.experiment_id)
            .with_for_update(key_share=True)
        )
        response_job_loop(study.engine, study.root).run_claim(claim)
        blocker.rollback()

    assert len(published) == 1
    assert _outcome(study.engine, claim.job_id) == ("queued", None, 1, None)
    assert _settled(study.engine, claim.job_id) == [("queued", "busy_contention")]


def test_a_lock_timeout_at_artifact_publication_past_the_sql_deadline_requeues(
    series_study, backdate_row, monkeypatch
):
    study = series_study
    artifact_id = _queued_materialization(study)
    published = _record_calls(monkeypatch, artifact_control, "publish_materialization")
    claim = claim_materialization(study.engine)
    _past_sql_deadline(backdate_row, study.engine, claim, timedelta(seconds=1))

    with Session(study.engine) as blocker:
        blocker.execute(
            select(Artifact.id).where(Artifact.id == artifact_id).with_for_update(key_share=True)
        )
        _artifact_loop(study).run_claim(claim)
        blocker.rollback()

    assert len(published) == 1
    assert _outcome(study.engine, claim.job_id) == ("queued", None, 1, None)
    assert _settled(study.engine, claim.job_id) == [("queued", "busy_contention")]
