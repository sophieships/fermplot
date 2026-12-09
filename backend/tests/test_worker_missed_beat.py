"""A job thread outlasts, or refuses busy on, a row another session holds."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import sleep

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models.domain import Job, Workspace
from app.workers.attempt_updates import CONTROL_LOCK_TIMEOUT_MS
from app.workers.job_queue import JobRefused
from tests.response_fixtures import (
    _queued_jobs,
    claim_response,
    response_job,
    response_job_loop,
    response_kind,
    run_claimed,
    wait_until,
)
from tests.response_fixtures import responses as responses
from tests.response_fixtures import retained_study as retained_study

pytestmark = pytest.mark.integration


def _blocks_anyone(observer: Session, holder: int) -> bool:
    blocked = observer.scalar(
        text("SELECT count(*) FROM pg_stat_activity WHERE :pid = ANY(pg_blocking_pids(pid))"),
        {"pid": holder},
    )
    observer.rollback()
    return blocked > 0


def _job(client, job_id) -> tuple:
    job = client.get(f"/api/response-jobs/{job_id}").json()
    return job["state"], job["failure_code"], job["attempt_count"]


def _held_until_finished(started: Event, finish: Event, outcome):
    def body(_claim, **_bounds):
        started.set()
        assert finish.wait(30)
        return outcome()

    return body


def _storage_refused():
    raise JobRefused("storage_refused")


def test_heartbeat_blocked_by_a_held_job_row_is_a_missed_beat(responses, tmp_path):
    client, engine, _, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=1)
    started, finish = Event(), Event()
    body = _held_until_finished(started, finish, _storage_refused)
    loop = response_job_loop(engine, tmp_path, body, kind=response_kind(heartbeat_seconds=0.2))
    with ThreadPoolExecutor(max_workers=1) as workers:
        running = workers.submit(loop.run_once)
        try:
            assert started.wait(30)
            job_id = response_job(engine)[1].id
            with Session(engine) as holder, Session(engine) as observer:
                holder_pid = holder.scalar(text("SELECT pg_backend_pid()"))
                held_lease = holder.execute(
                    select(Job.lease_expires_at).where(Job.id == job_id).with_for_update()
                ).scalar_one()
                wait_until(lambda: _blocks_anyone(observer, holder_pid))
                sleep(CONTROL_LOCK_TIMEOUT_MS / 1000 + 0.5)
                assert not running.done()
                holder.commit()
            wait_until(lambda: response_job(engine)[1].lease_expires_at > held_lease)
        finally:
            finish.set()
        assert running.result(timeout=30) is True
    assert _job(client, job_id) == ("failed", "storage_refused", 1)


@pytest.mark.core
def test_a_job_whose_workspace_row_is_held_refuses_busy_instead_of_waiting(retained_study):
    study = retained_study
    engine, claim = study.engine, claim_response(study.engine)
    with Session(engine) as holder, ThreadPoolExecutor(max_workers=1) as workers:
        holder.execute(
            select(Workspace.id).where(Workspace.id == claim.workspace_id).with_for_update()
        ).one()
        attempt = workers.submit(
            run_claimed, claim, database_url=study.database_url, storage_root=study.root
        )
        try:
            refused = attempt.result(timeout=CONTROL_LOCK_TIMEOUT_MS / 1000 + 15)
        finally:
            holder.rollback()

    assert refused.code == "busy_contention"
