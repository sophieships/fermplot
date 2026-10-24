"""Response worker claims, deadlines, containment and publication fences."""

from datetime import datetime, timedelta, timezone
from time import sleep
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    ExperimentResponseDefinition,
    ResponseJob,
    ResponseJobAttempt,
)
from app.services import scientific_admission
from app.services.audit_context import AuditContext
from app.services.command_receipts import CommandContext, CommandRequest
from app.services.response_jobs import cancel_job
from app.services.scientific_admission import AdmissionRefused
from app.workers.response_control import (
    AttemptRefused,
    ResponseAttemptGuard,
    final_attempt_fence,
    finalize_attempt,
    heartbeat_attempt,
    stop_registered_backend,
)
from tests.response_fixtures import (
    HOST,
    _claim,
    _queued_jobs,
    runtime_supervisor_settings,
)
from tests.response_fixtures import (
    responses as responses,
)

pytestmark = pytest.mark.integration


def test_claims_respect_slots_fence_heartbeats_and_route_failures_to_retry_or_terminal(
    responses, monkeypatch
):
    client, engine, actor, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=3)
    monkeypatch.setattr(scientific_admission, "ACTIVE_LIMIT_PER_WORKSPACE", 2)
    monkeypatch.setenv("FEATURE_RESPONSES_ENABLED", "false")
    with Session(engine) as db:
        assert _claim(db) is None
        assert db.query(ResponseJob).filter_by(state="queued").count() == 3
    monkeypatch.setenv("FEATURE_RESPONSES_ENABLED", "true")
    with Session(engine) as db:
        first, second = _claim(db, lease_seconds=60), _claim(db, lease_seconds=60)
        assert first is not None and second is not None and first.job_id != second.job_id
        assert _claim(db) is None
        assert first.wall_deadline_at - first.claimed_at == timedelta(seconds=600)
        assert heartbeat_attempt(db, first)
        stale = first.__class__.from_dict({**first.as_dict(), "token": str(uuid4())})
        assert not heartbeat_attempt(db, stale)
        with pytest.raises(IntegrityError, match="identity is immutable"):
            db.execute(
                text("UPDATE response_job_attempts SET token = :token WHERE id = :id"),
                {"token": uuid4(), "id": first.attempt_id},
            )
        db.rollback()
        context = CommandContext(
            receipt_id=uuid4(),
            workspace_id=DEVELOPMENT_SANDBOX_ID,
            actor=actor,
            audit=AuditContext.test("tester"),
            request=CommandRequest(
                operation="response_job.cancel",
                idempotency_key="k" * 8,
                path={},
                body={},
                precondition=f'"response_job:{first.job_id}:1"',
            ),
        )
        cancel_job(db, context, first.job_id)
        db.commit()
        assert not heartbeat_attempt(db, first)
        guard = ResponseAttemptGuard(
            engine, first, stop=__import__("threading").Event(), wall_deadline_monotonic=1e12
        )
        with pytest.raises(AttemptRefused, match="cancelled"):
            guard.fence_publication(db)
        db.rollback()
        finalize = lambda claimed, code, exited, token=None: finalize_attempt(  # noqa: E731
            db,
            job_id=claimed.job_id,
            attempt_id=claimed.attempt_id,
            token=token or claimed.token,
            code=code,
            exit_confirmed=exited,
            backend_confirmed=True,
            actor_name="test",
        )
        assert finalize(first, "cancelled", True, token=uuid4()) is None
        assert db.get(ResponseJob, first.job_id).state == "running"
        assert finalize(first, "cancelled", True) == "cancelled"
        db.commit()
        third = _claim(db, lease_seconds=60)
        assert third is not None
        # A retryable failure without exit proof keeps the job running and the slot occupied.
        assert finalize(third, "lease_expired", False) == "running"
        db.commit()
        assert _claim(db) is None
        assert finalize(third, "lease_expired", True) == "queued"
        db.commit()
        for expected in ("queued", "failed"):
            third = _claim(db, lease_seconds=60)
            assert third is not None
            assert finalize(third, "lease_expired", True) == expected
            db.commit()
        job = db.get(ResponseJob, third.job_id)
        assert (job.state, job.failure_code, job.attempt_count) == ("failed", "lease_expired", 3)
        assert db.query(ResponseJobAttempt).filter_by(job_id=job.id, released_at=None).count() == 0
        assert finalize(second, "internal_error", True) == "failed"
        db.commit()
        assert db.get(ResponseJob, second.job_id).attempt_count == 1


def test_a_response_job_runs_three_immediate_attempts_on_a_two_minute_lease(
    responses, monkeypatch, tmp_path
):
    client, engine, actor, catalogue = responses
    settings = runtime_supervisor_settings(monkeypatch, tmp_path, "build_supervisor")
    _queued_jobs(client, engine, catalogue, runs=1)
    windows, states = [], []
    with Session(engine) as db:
        while (
            claimed := _claim(
                db,
                lease_seconds=settings["lease_seconds"],
                sql_deadline_seconds=settings["sql_deadline_seconds"],
                wall_deadline_seconds=settings["wall_deadline_seconds"],
            )
        ) is not None:
            attempt = db.get_one(ResponseJobAttempt, claimed.attempt_id)
            windows.append(
                (
                    attempt.lease_expires_at - claimed.claimed_at,
                    claimed.sql_deadline_at - claimed.claimed_at,
                    claimed.wall_deadline_at - claimed.claimed_at,
                )
            )
            states.append(
                finalize_attempt(
                    db,
                    job_id=claimed.job_id,
                    attempt_id=claimed.attempt_id,
                    token=claimed.token,
                    code="lease_expired",
                    exit_confirmed=True,
                    backend_confirmed=True,
                    actor_name="test",
                )
            )
            db.commit()
    assert states == ["queued", "queued", "failed"]
    assert windows == [(timedelta(seconds=120), timedelta(seconds=300), timedelta(seconds=600))] * 3
    assert settings["heartbeat_seconds"] == 20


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


def test_final_fence_and_publication_fence_expire_at_database_wall_time(responses):
    client, engine, _, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=1)
    with Session(engine) as db:
        claimed = _claim(db, lease_seconds=60, wall_deadline_seconds=2, sql_deadline_seconds=1)
        assert final_attempt_fence(db, claimed.attempt_id, claimed.token)
        assert not final_attempt_fence(db, claimed.attempt_id, uuid4())
        db.commit()
        sleep(2.1)
        assert not final_attempt_fence(db, claimed.attempt_id, claimed.token)
        guard = ResponseAttemptGuard(
            engine, claimed, stop=__import__("threading").Event(), wall_deadline_monotonic=1e12
        )
        with pytest.raises(AttemptRefused, match="deadline_exceeded"):
            guard.fence_publication(db)
        db.rollback()


def test_sql_deadline_is_enforced_at_checkpoints_and_by_independent_backend_termination(responses):
    from threading import Event, Thread
    from time import monotonic

    from app.workers.response_watchdog import ResponseWatchdog

    client, engine, _, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=1)
    with Session(engine) as db:
        claimed = _claim(db, lease_seconds=60, sql_deadline_seconds=1)
    guard = ResponseAttemptGuard(
        engine,
        claimed,
        stop=Event(),
        wall_deadline_monotonic=monotonic() + 60,
        sql_deadline_monotonic=monotonic() + 1,
    )
    outcome = {}
    with engine.connect() as connection:
        guard.register_backend(connection)
        with Session(engine) as db:
            attempt = db.get(ResponseJobAttempt, claimed.attempt_id)
            assert (
                attempt.backend_pid
                and attempt.backend_application_name == f"fermplot-response:{claimed.attempt_id}"
            )
            db.expunge(attempt)

        def sleep_in_database():
            try:
                connection.execute(text("SELECT pg_sleep(20)"))
            except DBAPIError as exc:
                outcome["sqlstate"] = exc.orig.sqlstate

        worker = Thread(target=sleep_in_database)
        worker.start()
        sleep(1.2)
        with pytest.raises(AttemptRefused, match="sql_deadline_exceeded"):
            guard.check_active()
        assert ResponseWatchdog(engine, host=HOST).run_once() == 0
        worker.join(timeout=10)
        assert outcome["sqlstate"] == "57014"
        with Session(engine) as db:
            assert (
                db.execute(
                    text("SELECT count(*) FROM pg_stat_activity WHERE application_name = :name"),
                    {"name": attempt.backend_application_name},
                ).scalar_one()
                == 0
            )
            assert stop_registered_backend(db, attempt, terminate=True) is True
            row = db.get(ResponseJobAttempt, claimed.attempt_id)
            assert row.finished_at is None and row.released_at is None
    guard.clear_backend()
    guard.check_active()


def test_heartbeat_cannot_renew_a_lease_that_expires_while_waiting_for_its_row(responses):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from time import monotonic

    client, engine, _, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=1)
    with Session(engine) as db:
        claimed = _claim(db, lease_seconds=1)
        original_lease = db.get(ResponseJobAttempt, claimed.attempt_id).lease_expires_at
    ready = Event()
    identity = {}

    def renew():
        with Session(engine) as db:
            identity["pid"] = db.scalar(text("SELECT pg_backend_pid()"))
            ready.set()
            return heartbeat_attempt(db, claimed)

    with Session(engine) as blocker:
        blocker.execute(
            select(ResponseJobAttempt)
            .where(ResponseJobAttempt.id == claimed.attempt_id)
            .with_for_update()
        ).scalar_one()
        with ThreadPoolExecutor(max_workers=1) as workers:
            future = workers.submit(renew)
            assert ready.wait(1)
            deadline = monotonic() + 1
            with Session(engine) as observer:
                while not observer.scalar(
                    text("SELECT cardinality(pg_blocking_pids(:pid)) > 0"), identity
                ):
                    assert monotonic() < deadline
                    sleep(0.01)
            sleep(max(0, (original_lease - datetime.now(timezone.utc)).total_seconds()) + 0.1)
            blocker.commit()
            assert future.result(timeout=5) is False
    with Session(engine) as db:
        assert db.get(ResponseJobAttempt, claimed.attempt_id).lease_expires_at == original_lease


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


def test_watchdog_reloads_backend_registered_between_discovery_and_child_exit(
    responses, monkeypatch
):
    from threading import Event
    from time import monotonic
    from types import SimpleNamespace

    from app.workers import response_watchdog
    from app.workers.response_control import record_child_identity

    client, engine, _, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=1)
    with Session(engine) as db:
        claimed = _claim(db, lease_seconds=60)
        assert record_child_identity(db, claimed, child_pid=4242, child_start_ticks=1)
        discovered = db.get(ResponseJobAttempt, claimed.attempt_id)
        db.expunge(discovered)
    assert discovered.backend_pid is None
    discovered.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    guard = ResponseAttemptGuard(
        engine,
        claimed,
        stop=Event(),
        wall_deadline_monotonic=monotonic() + 600,
        sql_deadline_monotonic=monotonic() + 300,
    )
    with engine.connect() as connection:
        identity = {}

        def terminate(**kwargs):
            guard.register_backend(connection)
            with Session(engine) as db:
                registered = db.get(ResponseJobAttempt, claimed.attempt_id)
                identity.update(
                    pid=registered.backend_pid,
                    started=registered.backend_start,
                    name=registered.backend_application_name,
                )
            return True

        handle = SimpleNamespace(terminate=terminate, close=lambda: None)
        monkeypatch.setattr(response_watchdog.ChildHandle, "open", lambda *args: handle)
        monkeypatch.setattr(response_watchdog, "supervisor_alive", lambda *args: False)
        original_finalize = response_watchdog.finalize_attempt

        def prove_absence(db, **kwargs):
            assert identity["pid"] is not None
            assert (
                db.execute(
                    text(
                        "SELECT count(*) FROM pg_stat_activity WHERE pid=:pid AND backend_start=:started AND application_name=:name"
                    ),
                    identity,
                ).scalar_one()
                == 0
            )
            return original_finalize(db, **kwargs)

        monkeypatch.setattr(response_watchdog, "finalize_attempt", prove_absence)
        assert response_watchdog.ResponseWatchdog(engine, host=HOST)._recover(discovered)
        with Session(engine) as db:
            final = db.get(ResponseJobAttempt, claimed.attempt_id)
            assert final.released_at is not None and final.backend_pid is None
        with pytest.raises(DBAPIError):
            connection.execute(text("SELECT 1"))


def test_failed_containment_proofs_preserve_backend_identity_and_occupancy(responses, monkeypatch):
    from threading import Event

    from app.workers import response_control

    client, engine, _, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=2)
    monkeypatch.setattr(response_control, "ACTIVE_LIMIT_PER_WORKSPACE", 1)
    with Session(engine) as db:
        claimed = _claim(db, lease_seconds=60)
    guard = ResponseAttemptGuard(engine, claimed, stop=Event(), wall_deadline_monotonic=1e12)
    with engine.connect() as connection:
        guard.register_backend(connection)
        with Session(engine) as db:
            attempt = db.get(ResponseJobAttempt, claimed.attempt_id)
            identity = (
                attempt.backend_pid,
                attempt.backend_start,
                attempt.backend_application_name,
            )
            db.expunge(attempt)
        for exited, backend_confirmed in ((False, True), (True, False)):
            with Session(engine) as db:
                assert (
                    finalize_attempt(
                        db,
                        job_id=claimed.job_id,
                        attempt_id=claimed.attempt_id,
                        token=claimed.token,
                        code="lease_expired",
                        exit_confirmed=exited,
                        backend_confirmed=backend_confirmed,
                        actor_name="test",
                    )
                    == "running"
                )
                db.commit()
                held = db.get(ResponseJobAttempt, claimed.attempt_id)
                assert held.finished_at is not None and held.released_at is None
                assert (
                    held.backend_pid,
                    held.backend_start,
                    held.backend_application_name,
                ) == identity
                assert _claim(db) is None
        with Session(engine) as db:
            assert stop_registered_backend(db, attempt, terminate=True)
            assert (
                finalize_attempt(
                    db,
                    job_id=claimed.job_id,
                    attempt_id=claimed.attempt_id,
                    token=claimed.token,
                    code="lease_expired",
                    exit_confirmed=True,
                    backend_confirmed=True,
                    actor_name="test",
                )
                == "queued"
            )
            db.commit()
            released = db.get(ResponseJobAttempt, claimed.attempt_id)
            assert released.backend_pid is None and released.released_at is not None
            assert _claim(db) is not None
        with pytest.raises(DBAPIError):
            connection.execute(text("SELECT 1"))
