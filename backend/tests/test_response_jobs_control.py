"""Response job claims, retries, cancellation, deadlines and the result pointer guard."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event
from time import monotonic
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import ExperimentResponseDefinition, Job, ResponseJob
from app.services import scientific_admission
from app.services.scientific_admission import AdmissionRefused
from app.workers import job_queue
from app.workers.job_queue import JobRefused, transact
from app.workers.response_publication import ResponseGuard
from tests.response_fixtures import (
    _queued_jobs,
    backend_alive,
    claim_response,
    claimed_job,
    database_clock,
    job_loop_kinds,
    release_claim,
    response_job,
    run_claimed,
    settled_moves,
    started_thread,
    wait_until,
)
from tests.response_fixtures import (
    responses as responses,
)

pytestmark = pytest.mark.integration


def _job(client, job_id):
    read = client.get(f"/api/response-jobs/{job_id}")
    assert read.status_code == 200, read.text
    return read.json()


def test_claims_follow_the_capability_and_the_slots_and_a_cancel_ends_a_running_job(
    responses, guarded_database, monkeypatch, tmp_path
):
    client, engine, _, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=3)
    monkeypatch.setenv("FEATURE_RESPONSES_ENABLED", "false")
    assert claim_response(engine) is None
    monkeypatch.setenv("FEATURE_RESPONSES_ENABLED", "true")
    first, second = claim_response(engine), claim_response(engine)
    assert first is not None and second is not None and first.job_id != second.job_id
    assert claim_response(engine) is None
    running = _job(client, first.job_id)
    cancelled = client.post(
        f"/api/response-jobs/{first.job_id}/cancel",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": running["etag"]},
    )
    assert cancelled.status_code == 200, cancelled.text
    marked = _job(client, first.job_id)
    assert marked["state"] == "running" and marked["cancel_requested_at"]
    assert marked["etag"] != running["etag"]
    refused = run_claimed(
        first, database_url=guarded_database.database_url, storage_root=tmp_path
    )
    assert refused.code == "cancelled"
    assert release_claim(engine, first, refused.code) == "cancelled"
    ended = _job(client, first.job_id)
    assert ended["state"] == "cancelled" and ended["finished_at"]
    assert ended["failure_code"] is None and ended["result"] is None
    third = claim_response(engine)
    assert third is not None and third.job_id not in {first.job_id, second.job_id}


def test_a_transient_failure_retries_to_the_third_attempt_and_any_other_fails_at_once(responses):
    client, engine, _, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=3)
    retried, failed = claim_response(engine), claim_response(engine)
    assert release_claim(engine, failed, "internal_error") == "failed"
    catalogue_changed = claim_response(engine)
    assert release_claim(engine, catalogue_changed, "catalogue_changed") == "failed"
    states = [release_claim(engine, retried, "worker_stopped")]
    for _ in range(2):
        claim = claim_response(engine)
        assert claim.job_id == retried.job_id
        states.append(release_claim(engine, claim, "busy_contention"))
    assert states == ["queued", "queued", "failed"]
    assert claim_response(engine) is None
    exhausted = _job(client, retried.job_id)
    assert (exhausted["state"], exhausted["attempt_count"], exhausted["failure_code"]) == (
        "failed", 3, "busy_contention"
    )
    for job_id, code in ((failed.job_id, "internal_error"),
                         (catalogue_changed.job_id, "catalogue_changed")):
        once = _job(client, job_id)
        assert (once["state"], once["attempt_count"], once["failure_code"]) == (
            "failed", 1, code
        )
    assert settled_moves(engine, retried.job_id) == [
        ("queued", "worker_stopped"), ("queued", "busy_contention"),
        ("failed", "busy_contention"),
    ]
    assert settled_moves(engine, catalogue_changed.job_id) == [("failed", "catalogue_changed")]


def test_a_response_job_runs_three_immediate_attempts_on_a_two_minute_lease(
    responses, monkeypatch, tmp_path
):
    client, engine, _, catalogue = responses
    kind = job_loop_kinds(monkeypatch, tmp_path)["response"]
    _queued_jobs(client, engine, catalogue, runs=1)
    windows, states = [], []
    while (claim := claim_response(engine, kind)) is not None:
        _, job = response_job(engine)
        windows.append((
            job.lease_expires_at - claim.claimed_at,
            claim.sql_deadline_at - claim.claimed_at,
            claim.wall_deadline_at - claim.claimed_at,
        ))
        states.append(release_claim(engine, claim, "lease_expired"))
    assert states == ["queued", "queued", "failed"]
    assert windows == [
        (timedelta(seconds=120), timedelta(seconds=300), timedelta(seconds=600))
    ] * 3
    assert kind.policy.heartbeat_seconds == 20


def test_result_pointer_guard_rejects_mismatched_execution_and_older_evidence(responses):
    client, engine, _, catalogue = responses
    experiment_id = _queued_jobs(client, engine, catalogue, runs=1)
    with Session(engine) as db:
        job = db.query(ResponseJob).filter_by(experiment_id=experiment_id).one()
        definition = db.get(ExperimentResponseDefinition, job.response_id)
        insert = text("""
            INSERT INTO experiment_response_results (workspace_id, experiment_id, response_id, run_id,
                spec_version_id, spec_version, analysis_run_id, analysis_result_id, input_manifest_id, job_id,
                method, implementation_digest, run_data_revision, catalogue_epoch, plan_registration_id, plan_digest)
            VALUES (:workspace, :experiment, :response, :run, :version, :version_number, :analysis, :result,
                    :manifest, :job, 'max:v1', :digest, 0, 0, :plan, :digest)
        """)
        values = dict(
            workspace=job.workspace_id,
            experiment=experiment_id,
            response=definition.id,
            run=job.run_id,
            version=job.spec_version_id,
            version_number=2,
            analysis=uuid4(),
            result=uuid4(),
            manifest=uuid4(),
            job=job.id,
            digest="a" * 64,
            plan=job.plan_registration_id,
        )
        with pytest.raises(IntegrityError, match="does not match its execution"):
            db.execute(insert, values)
        db.rollback()
        with pytest.raises(IntegrityError, match="does not match its execution"):
            db.execute(insert, {**values, "version_number": 1})
        db.rollback()
        db.execute(
            text(
                "UPDATE experiment_response_definitions SET is_primary = false WHERE id = :response"
            ),
            values,
        )
        with pytest.raises(IntegrityError, match="exactly one active primary"):
            db.commit()
        db.rollback()


def test_the_sql_deadline_holds_at_checkpoints_and_the_reaper_cancels_the_overdue_statement(
    responses,
):
    engine, claim = claimed_job(responses, lease_seconds=60, sql_deadline_seconds=1)
    guard = ResponseGuard(
        engine, claim, None, stop=Event(), wall_deadline_monotonic=monotonic() + 600
    )
    outcome = {}

    def overdue():
        try:
            guard.check_active()
        except JobRefused as refused:
            return refused.code == "sql_deadline_exceeded"
        return False

    with engine.connect() as connection:
        guard.register_backend(connection)
        _, job = response_job(engine)
        identity = (job.backend_pid, job.backend_start, job.backend_application_name)
        assert backend_alive(engine, *identity)

        def sleep_in_database():
            try:
                connection.execute(text("SELECT pg_sleep(20)"))
            except DBAPIError as exc:
                outcome["sqlstate"] = exc.orig.sqlstate

        worker = started_thread(sleep_in_database)
        wait_until(overdue, timeout=5)
        wait_until(lambda: database_clock(engine) > claim.sql_deadline_at, timeout=5)
        assert transact(engine, job_queue.reap) == 0
        worker.join(timeout=10)
        assert outcome["sqlstate"] == "57014"
        _, job = response_job(engine)
        assert job.state == "running" and job.lease_token == claim.token
        assert (job.backend_pid, job.backend_start, job.backend_application_name) == identity
        # The cancelled statement rolled back the transaction that named the backend.
        assert not backend_alive(engine, *identity)
        assert transact(engine, lambda db: job_queue.stop_backend(db, claim, terminate=True))
    guard.clear_backend()
    guard.check_active()


def test_a_heartbeat_cannot_renew_a_lease_that_lapses_while_it_waits_for_the_job_row(responses):
    engine, claim = claimed_job(responses, lease_seconds=1)
    _, job = response_job(engine)
    original_lease = job.lease_expires_at
    ready = Event()
    identity = {}

    def renew():
        with Session(engine) as db:
            identity["pid"] = db.scalar(text("SELECT pg_backend_pid()"))
            ready.set()
            refusal = job_queue.heartbeat(db, claim)
            db.commit()
            return refusal

    def blocked():
        with Session(engine) as observer:
            return observer.scalar(
                text("SELECT cardinality(pg_blocking_pids(:pid)) > 0"), identity
            )

    with Session(engine) as blocker:
        blocker.execute(select(Job.id).where(Job.id == claim.job_id).with_for_update()).one()
        with ThreadPoolExecutor(max_workers=1) as workers:
            future = workers.submit(renew)
            assert ready.wait(1)
            wait_until(blocked, timeout=1)
            wait_until(lambda: database_clock(engine) > original_lease, timeout=5)
            blocker.commit()
            assert future.result(timeout=5) == "lease_expired"
    _, job = response_job(engine)
    assert job.lease_expires_at == original_lease


def test_preparation_admission_serialises_one_principal_across_workspaces(
    responses, guarded_database, monkeypatch
):
    from app.db.seeds.workspaces import COMPANY_HISTORY_ID
    from app.services.scientific_admission import admit_preparation
    from tests.postgres_session_barrier import PostgresSessionBarrier, SessionStep

    client, engine, actor, _ = responses
    monkeypatch.setitem(scientific_admission.PREPARATION_CONCURRENT_LIMITS, "principal", 1)
    steps = [
        SessionStep("first", "admit"),
        SessionStep("second", "blocked"),
        SessionStep("first", "commit"),
        SessionStep("second", "refused"),
    ]
    with PostgresSessionBarrier(
        engine, session_names=["first", "second"], steps=steps, timeout_seconds=0.2
    ) as barrier:
        barrier.step(
            "first",
            "admit",
            lambda db: admit_preparation(
                db, workspace_id=DEVELOPMENT_SANDBOX_ID, principal_id=actor.id, ttl_seconds=60
            ),
        )

        def blocked(db):
            with pytest.raises(DBAPIError) as caught:
                admit_preparation(
                    db, workspace_id=COMPANY_HISTORY_ID, principal_id=actor.id, ttl_seconds=60
                )
            assert caught.value.orig.sqlstate in {"55P03", "57014"}
            db.rollback()

        barrier.step("second", "blocked", blocked)
        barrier.step("first", "commit", lambda db: db.commit())

        def refused(db):
            with pytest.raises(AdmissionRefused) as caught:
                admit_preparation(
                    db, workspace_id=COMPANY_HISTORY_ID, principal_id=actor.id, ttl_seconds=60
                )
            assert caught.value.detail == {
                "code": "preparation_concurrency_exceeded",
                "scope": "principal",
                "limit": 1,
            }
            db.rollback()

        barrier.step("second", "refused", refused)
