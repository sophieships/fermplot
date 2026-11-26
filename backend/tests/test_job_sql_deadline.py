"""A reaper cancel or termination at the SQL deadline fails the job; a later lock wait retries."""

from dataclasses import replace
from datetime import timedelta
from functools import partial
from uuid import UUID

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.attempt_policies import TERMINATE_GRACE_SECONDS
from app.db import database as database_module
from app.models.domain import Artifact, AuditLog, Experiment, Job
from app.services import retained_execution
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

pytestmark = [pytest.mark.core, pytest.mark.integration]

STOPS = pytest.mark.parametrize(
    ("overdue", "sqlstate"),
    [(timedelta(seconds=1), "57014"), (timedelta(seconds=TERMINATE_GRACE_SECONDS + 1), "57P01")],
    ids=["cancelled", "terminated"],
)


def _past_sql_deadline(backdate_row, engine, claim: JobClaim, overdue: timedelta) -> None:
    """Move the job's SQL deadline ``overdue`` into the past; lease and wall deadline stay live.

    The claim instant moves with it, since the deadline must stay after the claim.
    """
    age = claim.sql_deadline_at - database_clock(engine) + overdue
    backdate_row("jobs", claim.job_id, age, "claimed_at", "sql_deadline_at")


def _blocked_read(sqlstates: list):
    """Return a read that sleeps in the database on the registered snapshot until ended."""

    def read(db, *_args, **_kwargs):
        try:
            db.execute(text("SELECT pg_sleep(20)"))
        except DBAPIError as exc:
            sqlstates.append(exc.orig.sqlstate)
            raise

    return read


def _only_the_reaper_ends_scientific_reads(monkeypatch) -> None:
    """Lift the scientific session's statement and transaction caps above the blocked read.

    The 5 s statement cap would otherwise cancel the read itself (57014) whenever a loaded
    runner reaches the reap that late, and the termination case would see a cancel.
    """
    monkeypatch.setattr(database_module, "SCIENTIFIC_STATEMENT_TIMEOUT_MS", 60_000)
    monkeypatch.setattr(database_module, "SCIENTIFIC_READ_TIMEOUT_MS", 60_000)


def _job(engine, job_id: UUID) -> Job:
    with Session(engine) as db:
        return db.get_one(Job, job_id)


def _sleeping_backend(engine, job_id: UUID) -> None:
    """Wait until the job has a registered backend and that backend sleeps in a statement."""

    def sleeping() -> bool:
        pid = _job(engine, job_id).backend_pid
        if pid is None:
            return False
        with Session(engine) as db:
            wait = db.scalar(
                text("SELECT wait_event FROM pg_stat_activity WHERE pid = :pid"), {"pid": pid}
            )
        return wait == "PgSleep"

    wait_until(sleeping)


def _first_beat(engine, claim: JobClaim) -> None:
    """Wait until the claim's watch has renewed its lease once.

    The watch beats as the claim starts and holds the job row while it does, and a reap
    pass skips a held row. The next beat is a whole heartbeat interval away.
    """
    claimed_lease = claim.claimed_at + timedelta(seconds=claim.lease_seconds)
    wait_until(lambda: _job(engine, claim.job_id).lease_expires_at > claimed_lease)


def _reap_while_running(loop: KindLoop, engine, claim: JobClaim, overdue_by) -> None:
    """Run ``claim`` on ``loop``; backdate and reap it once its read sleeps and it has beaten."""
    worker = started_thread(loop.run_claim, claim)
    try:
        _sleeping_backend(engine, claim.job_id)
        _first_beat(engine, claim)
        # Backdated only now: the time a loaded runner takes to reach the read would
        # otherwise add to the overdue time and turn a cancel into a termination.
        overdue_by()
        assert transact(engine, partial(job_queue.reap, running={claim.token})) == 0
    finally:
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


@STOPS
def test_a_response_read_the_reaper_ends_past_the_sql_deadline_fails_on_its_first_attempt(
    retained_study, backdate_row, monkeypatch, overdue, sqlstate
):
    study = retained_study
    sqlstates = []
    monkeypatch.setattr(retained_execution, "_stream_scalar_snapshot", _blocked_read(sqlstates))
    claim = claim_response(study.engine)
    overdue_by = partial(_past_sql_deadline, backdate_row, study.engine, claim, overdue)

    _reap_while_running(
        response_job_loop(study.engine, study.root), study.engine, claim, overdue_by
    )

    assert sqlstates == [sqlstate]
    assert _outcome(study.engine, claim.job_id) == ("failed", "sql_deadline_exceeded", 1, None)
    assert _settled(study.engine, claim.job_id) == [("failed", "sql_deadline_exceeded")]


@STOPS
def test_an_artifact_read_the_reaper_ends_past_the_sql_deadline_fails_on_its_first_attempt(
    series_study, backdate_row, monkeypatch, overdue, sqlstate
):
    study = series_study
    _queued_materialization(study)
    sqlstates = []
    _only_the_reaper_ends_scientific_reads(monkeypatch)
    monkeypatch.setattr(artifact_control, "prepare_artifact", _blocked_read(sqlstates))
    claim = claim_materialization(study.engine)
    overdue_by = partial(_past_sql_deadline, backdate_row, study.engine, claim, overdue)

    _reap_while_running(_artifact_loop(study), study.engine, claim, overdue_by)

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
