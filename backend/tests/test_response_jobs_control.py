"""Response worker claims, deadlines, containment and publication fences."""

from datetime import datetime, timedelta, timezone
from time import sleep
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    AuditLog,
    ExperimentResponseDefinition,
    MeasurementType,
    ResponseJob,
    ResponseJobAttempt,
    Run,
)
from app.services import scientific_admission
from app.services.audit_context import AuditContext
from app.services.command_receipts import CommandContext, CommandRequest
from app.services.pilot_catalogue_plans import register_pilot_plan
from app.services.response_jobs import cancel_job
from app.services.scientific_admission import AdmissionRefused
from app.workers.response_control import (
    AttemptRefused,
    PUBLISHED,
    ResponseAttemptGuard,
    final_attempt_fence,
    finalize_attempt,
    heartbeat_attempt,
    stop_registered_backend,
)

from tests.response_fixtures import (
    HOST,
    _claim,
    _plan,
    _put_responses,
    _queued_jobs,
    _recompute,
    _spec,
    _versions,
    responses as responses,
    runtime_supervisor_settings,
)

pytestmark = pytest.mark.integration


def test_claims_respect_slots_fence_heartbeats_and_route_failures_to_retry_or_terminal(responses, monkeypatch):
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
            db.execute(text("UPDATE response_job_attempts SET token = :token WHERE id = :id"), {"token": uuid4(), "id": first.attempt_id})
        db.rollback()
        context = CommandContext(
            receipt_id=uuid4(), workspace_id=DEVELOPMENT_SANDBOX_ID, actor=actor, audit=AuditContext.test("tester"),
            request=CommandRequest(operation="response_job.cancel", idempotency_key="k" * 8, path={}, body={},
                                   precondition=f'"response_job:{first.job_id}:1"'),
        )
        cancel_job(db, context, first.job_id)
        db.commit()
        assert not heartbeat_attempt(db, first)
        guard = ResponseAttemptGuard(engine, first, stop=__import__("threading").Event(), wall_deadline_monotonic=1e12)
        with pytest.raises(AttemptRefused, match="cancelled"):
            guard.fence_publication(db)
        db.rollback()
        finalize = lambda claimed, code, exited, token=None: finalize_attempt(  # noqa: E731
            db, job_id=claimed.job_id, attempt_id=claimed.attempt_id, token=token or claimed.token,
            code=code, exit_confirmed=exited, backend_confirmed=True, actor_name="test",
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


def test_a_response_job_runs_three_immediate_attempts_on_a_two_minute_lease(responses, monkeypatch, tmp_path):
    client, engine, actor, catalogue = responses
    settings = runtime_supervisor_settings(monkeypatch, tmp_path, "build_supervisor")
    _queued_jobs(client, engine, catalogue, runs=1)
    windows, states = [], []
    with Session(engine) as db:
        while (claimed := _claim(
            db,
            lease_seconds=settings["lease_seconds"],
            sql_deadline_seconds=settings["sql_deadline_seconds"],
            wall_deadline_seconds=settings["wall_deadline_seconds"],
        )) is not None:
            attempt = db.get_one(ResponseJobAttempt, claimed.attempt_id)
            windows.append((
                attempt.lease_expires_at - claimed.claimed_at,
                claimed.sql_deadline_at - claimed.claimed_at,
                claimed.wall_deadline_at - claimed.claimed_at,
            ))
            states.append(finalize_attempt(
                db, job_id=claimed.job_id, attempt_id=claimed.attempt_id, token=claimed.token,
                code="lease_expired", exit_confirmed=True, backend_confirmed=True, actor_name="test",
            ))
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
        values = dict(workspace=job.workspace_id, experiment=experiment_id, response=definition.id, run=job.run_id,
                      version=job.spec_version_id, version_number=2, analysis=uuid4(), result=uuid4(),
                      manifest=uuid4(), job=job.id, digest="a" * 64, plan=job.plan_registration_id)
        with pytest.raises(IntegrityError, match="does not match its execution"):
            db.execute(insert, values)
        db.rollback()
        with pytest.raises(IntegrityError, match="does not match its execution"):
            db.execute(insert, {**values, "version_number": 1})
        db.rollback()
        db.execute(text("UPDATE experiment_response_definitions SET is_primary = false WHERE id = :response"), values)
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
        guard = ResponseAttemptGuard(engine, claimed, stop=__import__("threading").Event(), wall_deadline_monotonic=1e12)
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
    guard = ResponseAttemptGuard(engine, claimed, stop=Event(), wall_deadline_monotonic=monotonic() + 60,
                                 sql_deadline_monotonic=monotonic() + 1)
    outcome = {}
    with engine.connect() as connection:
        guard.register_backend(connection)
        with Session(engine) as db:
            attempt = db.get(ResponseJobAttempt, claimed.attempt_id)
            assert attempt.backend_pid and attempt.backend_application_name == f"fermplot-response:{claimed.attempt_id}"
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
            assert db.execute(text("SELECT count(*) FROM pg_stat_activity WHERE application_name = :name"),
                              {"name": attempt.backend_application_name}).scalar_one() == 0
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
        blocker.execute(select(ResponseJobAttempt).where(ResponseJobAttempt.id == claimed.attempt_id).with_for_update()).scalar_one()
        with ThreadPoolExecutor(max_workers=1) as workers:
            future = workers.submit(renew)
            assert ready.wait(1)
            deadline = monotonic() + 1
            with Session(engine) as observer:
                while not observer.scalar(text("SELECT cardinality(pg_blocking_pids(:pid)) > 0"), identity):
                    assert monotonic() < deadline
                    sleep(0.01)
            sleep(max(0, (original_lease - datetime.now(timezone.utc)).total_seconds()) + 0.1)
            blocker.commit()
            assert future.result(timeout=5) is False
    with Session(engine) as db:
        assert db.get(ResponseJobAttempt, claimed.attempt_id).lease_expires_at == original_lease


def test_preparation_admission_serialises_one_principal_across_workspaces(responses, guarded_database, monkeypatch):
    from app.db.seeds.workspaces import COMPANY_HISTORY_ID
    from app.services.scientific_admission import admit_preparation
    from tests.postgres_session_barrier import PostgresSessionBarrier, SessionStep

    client, engine, actor, _ = responses
    monkeypatch.setitem(scientific_admission.PREPARATION_CONCURRENT_LIMITS, "principal", 1)
    steps = [SessionStep("first", "admit"), SessionStep("second", "blocked"),
             SessionStep("first", "commit"), SessionStep("second", "refused")]
    with PostgresSessionBarrier(engine, session_names=["first", "second"], steps=steps, timeout_seconds=0.2) as barrier:
        barrier.step("first", "admit", lambda db: admit_preparation(
            db, workspace_id=DEVELOPMENT_SANDBOX_ID, principal_id=actor.id, ttl_seconds=60))

        def blocked(db):
            with pytest.raises(DBAPIError) as caught:
                admit_preparation(db, workspace_id=COMPANY_HISTORY_ID, principal_id=actor.id, ttl_seconds=60)
            assert caught.value.orig.sqlstate in {"55P03", "57014"}
            db.rollback()

        barrier.step("second", "blocked", blocked)
        barrier.step("first", "commit", lambda db: db.commit())

        def refused(db):
            with pytest.raises(AdmissionRefused) as caught:
                admit_preparation(db, workspace_id=COMPANY_HISTORY_ID, principal_id=actor.id, ttl_seconds=60)
            assert caught.value.detail == {"code": "preparation_concurrency_exceeded", "scope": "principal", "limit": 1}
            db.rollback()

        barrier.step("second", "refused", refused)


def test_watchdog_reloads_backend_registered_between_discovery_and_child_exit(responses, monkeypatch):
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
    guard = ResponseAttemptGuard(engine, claimed, stop=Event(), wall_deadline_monotonic=monotonic() + 600,
                                 sql_deadline_monotonic=monotonic() + 300)
    with engine.connect() as connection:
        identity = {}
        def terminate(**kwargs):
            guard.register_backend(connection)
            with Session(engine) as db:
                registered = db.get(ResponseJobAttempt, claimed.attempt_id)
                identity.update(pid=registered.backend_pid, started=registered.backend_start,
                                name=registered.backend_application_name)
            return True
        handle = SimpleNamespace(terminate=terminate, close=lambda: None)
        monkeypatch.setattr(response_watchdog.ChildHandle, "open", lambda *args: handle)
        monkeypatch.setattr(response_watchdog, "supervisor_alive", lambda *args: False)
        original_finalize = response_watchdog.finalize_attempt
        def prove_absence(db, **kwargs):
            assert identity["pid"] is not None
            assert db.execute(text("SELECT count(*) FROM pg_stat_activity WHERE pid=:pid AND backend_start=:started AND application_name=:name"),
                              identity).scalar_one() == 0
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
    guard = ResponseAttemptGuard(
        engine, claimed, stop=Event(), wall_deadline_monotonic=1e12
    )
    with engine.connect() as connection:
        guard.register_backend(connection)
        with Session(engine) as db:
            attempt = db.get(ResponseJobAttempt, claimed.attempt_id)
            identity = (attempt.backend_pid, attempt.backend_start, attempt.backend_application_name)
            db.expunge(attempt)
        for exited, backend_confirmed in ((False, True), (True, False)):
            with Session(engine) as db:
                assert finalize_attempt(
                    db, job_id=claimed.job_id, attempt_id=claimed.attempt_id, token=claimed.token,
                    code="lease_expired", exit_confirmed=exited,
                    backend_confirmed=backend_confirmed, actor_name="test",
                ) == "running"
                db.commit()
                held = db.get(ResponseJobAttempt, claimed.attempt_id)
                assert held.finished_at is not None and held.released_at is None
                assert (held.backend_pid, held.backend_start, held.backend_application_name) == identity
                assert _claim(db) is None
        with Session(engine) as db:
            assert stop_registered_backend(db, attempt, terminate=True)
            assert finalize_attempt(
                db, job_id=claimed.job_id, attempt_id=claimed.attempt_id, token=claimed.token,
                code="lease_expired", exit_confirmed=True, backend_confirmed=True, actor_name="test",
            ) == "queued"
            db.commit()
            released = db.get(ResponseJobAttempt, claimed.attempt_id)
            assert released.backend_pid is None and released.released_at is not None
            assert _claim(db) is not None
        with pytest.raises(DBAPIError):
            connection.execute(text("SELECT 1"))


@pytest.mark.parametrize("expire_before_final_fence", [False, True])
def test_real_retained_execution_publishes_job_pointer_and_history_atomically(
    responses, guarded_database, tmp_path, monkeypatch, expire_before_final_fence
):
    import hashlib
    import math
    from threading import Event

    from app.models.domain import (
        AnalysisResult,
        AnalysisRun,
        DataSource,
        ExperimentResponseResult,
        Measurement,
        RetainedStorageCapacity,
        ScientificStorageBudget,
        UploadedFile,
    )
    from app.workers.response_child import run_attempt
    from tests.scientific_read_fixtures import establish_scientific_read_fixture

    client, engine, actor, catalogue = responses
    created = client.post("/api/experiments", headers={"Idempotency-Key": str(uuid4())},
                          json={"name": "Retained study", "experiment_type": "optimization"})
    experiment_id = UUID(created.json()["result"]["id"])
    with Session(engine) as db:
        metric = db.get(MeasurementType, catalogue["metric_id"])
        run = Run(id=uuid4(), workspace_id=DEVELOPMENT_SANDBOX_ID, experiment_id=experiment_id, name="Retained run",
                  origin_ts_utc=datetime(2026, 1, 1, tzinfo=timezone.utc), origin_kind="declared")
        db.add(run)
        db.flush()
        for index, (value, quality) in enumerate(((1.0, "good"), (3.0, "good"), (8.0, "bad"), (math.nan, "good"))):
            db.add(Measurement(id=uuid4(), workspace_id=run.workspace_id, run_id=run.id, measurement_type_id=metric.id,
                               measurement_type_version=metric.current_version, unit_id=catalogue["unit_id"],
                               time_hours=float(index), value_numeric=value, quality=quality))
        db.flush()
        establish_scientific_read_fixture(db, run_ids=[run.id])
        source = db.scalar(select(DataSource).where(DataSource.run_id == run.id))
        path = tmp_path / str(source.id) / "input.csv"
        path.parent.mkdir()
        path.write_bytes(b"synthetic fixture source: 1,3,8,NaN\n")
        uploaded = UploadedFile(id=uuid4(), workspace_id=run.workspace_id, filename="input.csv",
                                file_path=f"{source.id}/input.csv", file_size=path.stat().st_size)
        db.add(uploaded)
        db.flush()
        source.uploaded_file_id = uploaded.id
        source.checksum = hashlib.sha256(path.read_bytes()).hexdigest()
        digest = hashlib.sha256(b"Synthetic test quota, not production capacity approval").hexdigest()
        db.add(RetainedStorageCapacity(id=1, volume_device=tmp_path.stat().st_dev, minimum_free_bytes=0,
                                       reserved_bytes=0, measurement_digest=digest))
        db.add(ScientificStorageBudget(workspace_id=run.workspace_id, retained_limit_bytes=64 * 1024**2,
                                       accounted_bytes=0, reserved_bytes=0, measurement_digest=digest))
        db.commit()
        run_id = run.id
    with Session(engine) as db:
        registration, report = register_pilot_plan(
            db, plan=_plan(db, catalogue, source_unit_ids=[catalogue["unit_id"]]), operator="test-operator", activate=True)
        assert report["ready"], report["issues"]
        db.commit()
        registration_id = registration.id
    spec = {**_spec(catalogue, "sample_mean:v1")}
    assert _put_responses(client, experiment_id, {"responses": [{"label": "Mean", "position": 1, "is_primary": True, "spec": spec}]}).status_code == 200
    version = _versions(client, experiment_id)["Mean"]["active_spec"]
    admitted = _recompute(client, experiment_id, {"run_ids": [str(run_id)], "spec_version_ids": [version["id"]]})
    assert admitted.status_code == 202, admitted.text
    with Session(engine) as db:
        claimed = _claim(db, lease_seconds=120, wall_deadline_seconds=4 if expire_before_final_fence else 600,
                         sql_deadline_seconds=3 if expire_before_final_fence else 300)
    if expire_before_final_fence:
        from app.workers import response_control

        original_credential_check = response_control.assert_command_credential_current
        def cross_deadline(actor):
            sleep(max(0, (claimed.wall_deadline_at - datetime.now(timezone.utc)).total_seconds()) + 0.1)
            original_credential_check(actor)
        monkeypatch.setattr(response_control, "assert_command_credential_current", cross_deadline)
    outcome = run_attempt(claimed, database_url=guarded_database.database_url, storage_root=tmp_path,
                          max_retained_bytes=8 * 1024**2, stop=Event())
    if expire_before_final_fence:
        assert outcome == {"outcome": "failed", "code": "publication_fence_failed", "transient": False}
        with Session(engine) as db:
            job = db.get(ResponseJob, claimed.job_id)
            assert job.state == "running" and job.analysis_run_id is None
            assert db.query(AnalysisRun).filter_by(analysis_type="scientific_scalar").count() == 0
            assert db.query(ExperimentResponseResult).count() == 0
            assert db.get(ResponseJobAttempt, claimed.attempt_id).finished_at is None
        return
    assert outcome == {"outcome": "published", "pointer_advanced": True}
    with Session(engine) as db:
        job = db.get(ResponseJob, claimed.job_id)
        assert job.state == "succeeded" and job.analysis_run_id and job.analysis_result_id
        execution = db.get(AnalysisRun, job.analysis_run_id)
        result = db.get(AnalysisResult, job.analysis_result_id)
        assert execution.analysis_type == "scientific_scalar" and execution.input_manifest_id is not None
        assert result.scalar_outputs["value"] == 2
        pointer = db.query(ExperimentResponseResult).filter_by(job_id=job.id).one()
        assert (pointer.spec_version, pointer.analysis_run_id, pointer.input_manifest_id) == (1, execution.id, execution.input_manifest_id)
        assert pointer.plan_registration_id == registration_id and pointer.run_data_revision == 0
        attempt = db.get(ResponseJobAttempt, claimed.attempt_id)
        assert attempt.terminal_reason == PUBLISHED and attempt.finished_at is not None
        assert attempt.released_at is None and attempt.exit_confirmed_at is None
        audits = db.query(AuditLog).filter(AuditLog.target_id.in_([str(job.id), str(run_id)])).count()
        assert audits >= 2
        assert finalize_attempt(db, job_id=job.id, attempt_id=attempt.id, token=claimed.token, code=PUBLISHED,
                                exit_confirmed=True, backend_confirmed=True, actor_name="test") == "succeeded"
        db.commit()
        assert db.get(ResponseJobAttempt, claimed.attempt_id).released_at is not None
        execution_id = execution.id
    detail = client.get(f"/api/response-jobs/{claimed.job_id}").json()
    assert detail["state"] == "succeeded" and detail["result"]["analysis_run_id"] == str(execution_id)
    listed = client.get("/api/analysis-runs", params={"limit": 10})
    assert listed.status_code == 200, listed.text
    assert [row["id"] for row in listed.json()["analysis_runs"]] == [str(execution_id)]
    published = client.get(f"/api/analysis-runs/{execution_id}")
    assert published.status_code == 200, published.text
    assert published.json()["results"][0]["warnings"] == []
    again = run_attempt(claimed, database_url=guarded_database.database_url, storage_root=tmp_path,
                        max_retained_bytes=8 * 1024**2, stop=Event())
    assert again == {"outcome": "failed", "code": "cancelled", "transient": False}
