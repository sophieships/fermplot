"""Job threads register the SQL backend their work uses and leave none behind."""

from dataclasses import replace
from functools import partial
from threading import Event
from time import monotonic
from types import SimpleNamespace
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.models.domain import (
    ArtifactMaterialization,
    ArtifactMaterializationRequest,
    Job,
    ScientificPreparationAdmission,
)
from app.services.response_preview import cancel_preview
from app.workers import attempt_updates, job_backends, job_queue
from app.workers.artifact_control import ARTIFACT_KIND, run_attempt
from app.workers.attempt_updates import (
    control_engine,
    name_backend,
    stop_registered_backend,
)
from app.workers.job_backends import ClaimGuard
from app.workers.job_loop import KindLoop
from app.workers.job_queue import JobRefused
from app.workers.response_publication import ResponseGuard
from tests.artifact_fixtures import (
    _async_refresh,
    _created_artifact,
    _database_url,
    _detail,
    _timeseries_spec,
)
from tests.artifact_fixtures import series_study as series_study
from tests.preview_fixtures import _admit, _only_preview, preview_job, preview_loop
from tests.preview_fixtures import previewable as previewable
from tests.response_fixtures import (
    _queued_jobs,
    backend_alive,
    response_job,
    response_job_loop,
    response_kind,
    settled_moves,
    started_thread,
    wait_until,
)
from tests.response_fixtures import responses as responses

pytestmark = pytest.mark.integration


def _identity(row) -> dict:
    return {
        "pid": row.backend_pid,
        "started": row.backend_start,
        "name": row.backend_application_name,
    }


def _registered_sql_work(guard_for, connection, registered: Event, refused, failed_code: str):
    """Return a body that registers ``connection`` and runs SQL on it until refused.

    The connection belongs to the test and outlives the body, so only the loop's own
    backend stop can end it. The registration is committed, so the name outlasts a
    cancelled statement as a real body's connect-time name does. Like the real bodies, it
    ends with ``refused(failed_code)`` when the database ends a statement.
    """

    def body(claim, *, stop, **bounds):
        control = control_engine(
            connection.engine.url.render_as_string(hide_password=False), "fermplot-test-control"
        )
        guard = guard_for(control, claim, stop=stop, **bounds)
        try:
            guard.register_backend(connection)
            connection.commit()
            registered.set()
            while True:
                connection.execute(text("SELECT pg_sleep(0.05)"))
                guard.check_active()
        except JobRefused as exc:
            return refused(exc.code)
        except DBAPIError:
            return refused(failed_code)
        finally:
            control.dispose()

    return body


def _response_guard(control, claim, **bounds) -> ResponseGuard:
    return ResponseGuard(control, claim, None, **bounds)


def _job_refused(code: str):
    raise JobRefused(code)


def _response_sql_work(connection, registered: Event):
    return _registered_sql_work(
        _response_guard, connection, registered, _job_refused, "internal_error"
    )


def _blocked_sql_work(
    guard_for,
    connection,
    registered: Event,
    refused,
    failed_code: str,
    ended: list,
    *,
    cancel_sent: Event | None = None,
):
    """Return a body that registers ``connection`` and blocks in one 30-second statement.

    The registration is committed, as in ``_registered_sql_work``. With ``cancel_sent``
    the statement starts only once the refusal's cancel has been sent, so that cancel finds
    the backend idle. ``ended`` records the SQLSTATE that ended the statement.
    """

    def body(claim, *, stop, **bounds):
        control = control_engine(
            connection.engine.url.render_as_string(hide_password=False), "fermplot-test-control"
        )
        guard = guard_for(control, claim, stop=stop, **bounds)
        try:
            guard.register_backend(connection)
            connection.commit()
            registered.set()
            if cancel_sent is not None:
                assert cancel_sent.wait(30)
            connection.execute(text("SELECT pg_sleep(30)"))
        except JobRefused as exc:
            return refused(exc.code)
        except DBAPIError as exc:
            ended.append(exc.orig.sqlstate)
        finally:
            control.dispose()
        return refused(failed_code)

    return body


def _blocked_response_work(connection, registered: Event, ended: list, **options):
    return _blocked_sql_work(
        _response_guard,
        connection,
        registered,
        _job_refused,
        "internal_error",
        ended,
        **options,
    )


def _preview_guard(control, claim, **bounds) -> ClaimGuard:
    return ClaimGuard(control, claim, application_prefix="fermplot-response-preview", **bounds)


def _backend_pid(connection) -> int:
    pid = connection.execute(text("SELECT pg_backend_pid()")).scalar_one()
    connection.commit()
    return pid


def _wait_until_sleeping(engine, pid: int) -> None:
    def sleeping() -> bool:
        with Session(engine) as db:
            return (
                db.scalar(
                    text("SELECT wait_event FROM pg_stat_activity WHERE pid = :pid"), {"pid": pid}
                )
                == "PgSleep"
            )

    wait_until(sleeping)


def _assert_disconnected(connection) -> None:
    with pytest.raises(DBAPIError) as failed:
        connection.execute(text("SELECT 1"))
    assert failed.value.connection_invalidated


def _signal_sent_cancels(monkeypatch, sent: Event) -> None:
    original = job_backends.stop_registered_backend

    def stop(db, job, *, terminate):
        confirmed = original(db, job, terminate=terminate)
        if not terminate:
            sent.set()
        return confirmed

    monkeypatch.setattr(job_backends, "stop_registered_backend", stop)


def _cancel_only_job(client, experiment_id: str) -> None:
    (job,) = client.get(f"/api/experiments/{experiment_id}/response-jobs").json()["jobs"]
    cancelled = client.post(
        f"/api/response-jobs/{job['id']}/cancel",
        headers={"Idempotency-Key": "cancel-blocked", "If-Match": job["etag"]},
    )
    assert cancelled.status_code == 200, cancelled.text


def _prove_absence_before_release(monkeypatch, engine, seen: list):
    original = job_queue.release

    def release(db, claim, code, **kwargs):
        with Session(engine) as reader:
            job = reader.get_one(Job, claim.job_id)
            assert job.state == "running" and job.backend_pid is not None
            identity = _identity(job)
        assert not backend_alive(engine, **identity)
        seen.append(identity)
        return original(db, claim, code, **kwargs)

    monkeypatch.setattr(job_queue, "release", release)


def _assert_cancelled(engine) -> None:
    subject, job = response_job(engine)
    assert (job.state, job.backend_pid, subject.analysis_run_id) == ("cancelled", None, None)
    assert settled_moves(engine, job.id) == [("cancelled", "cancelled")]


def _assert_requeued_as_worker_stopped(engine) -> None:
    _, job = response_job(engine)
    assert (job.state, job.error_code, job.attempt_count) == ("queued", None, 1)
    assert job.backend_pid is None
    assert settled_moves(engine, job.id) == [("queued", "worker_stopped")]


def test_artifact_work_registers_its_backend_and_leaves_none_behind(series_study):
    engine = series_study.engine
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    head = _detail(series_study, artifact_id)["head_materialization"]["id"]
    accepted = _async_refresh(series_study, artifact_id)
    assert accepted.status_code == 202, accepted.text
    request_id = UUID(accepted.json()["result"]["id"])
    kind = replace(ARTIFACT_KIND, body=partial(run_attempt, database_url=_database_url(engine)))
    loop = KindLoop(engine, kind)

    def registered():
        with Session(engine) as db:
            job = db.get_one(Job, request_id)
            return job.backend_pid is not None and job

    with Session(engine) as blocker:
        # The preparation reads measurement_channels, so it registers its backend and then waits
        # here, which is what makes the registration observable rather than momentary.
        blocker.execute(text("LOCK TABLE measurement_channels IN ACCESS EXCLUSIVE MODE"))
        running = started_thread(loop.run_once)
        try:
            wait_until(registered)
            identity = _identity(registered())
            assert backend_alive(engine, **identity)
        finally:
            running.join(60)
        assert not running.is_alive()
        blocker.rollback()

    assert not backend_alive(engine, **identity)
    with Session(engine) as db:
        recorded = db.get_one(Job, request_id)
        assert recorded.state != "succeeded"
        assert recorded.backend_pid is None and recorded.backend_start is None
        assert recorded.backend_application_name is None
        assert db.query(ScientificPreparationAdmission).filter_by(finished_at=None).count() == 0
        assert db.query(ArtifactMaterialization).count() == 1
        assert db.get_one(ArtifactMaterializationRequest, request_id).materialization_id is None
    assert _detail(series_study, artifact_id)["head_materialization"]["id"] == head


def _assert_preview_cancelled(engine) -> None:
    job = preview_job(engine)
    assert (job.state, job.backend_pid) == ("cancelled", None)
    assert _only_preview(engine).payload is None
    with Session(engine) as db:
        assert db.query(ScientificPreparationAdmission).filter_by(finished_at=None).count() == 0


def test_cancelling_running_preview_work_ends_its_backend_and_releases_without_payload(
    previewable,
):
    engine = previewable.engine
    _admit(previewable)
    registered = Event()
    with engine.connect() as connection:
        body = _registered_sql_work(
            _preview_guard, connection, registered, _job_refused, "preview_busy"
        )
        loop = preview_loop(engine, None, body)
        running = started_thread(loop.run_once)
        try:
            assert registered.wait(30)
            job = preview_job(engine)
            identity = _identity(job)
            assert backend_alive(engine, **identity)
            with Session(engine) as db:
                cancel_preview(db, job.workspace_id, job.id)
                db.commit()
        finally:
            running.join(30)
        assert not running.is_alive()
        with pytest.raises(DBAPIError):
            connection.execute(text("SELECT 1"))
    assert not backend_alive(engine, **identity)
    _assert_preview_cancelled(engine)


def test_cancelling_a_job_proves_its_backend_absent_before_release(
    responses, monkeypatch, tmp_path
):
    client, engine, _, catalogue = responses
    experiment_id = _queued_jobs(client, engine, catalogue, runs=1)
    registered, seen = Event(), []
    _prove_absence_before_release(monkeypatch, engine, seen)
    with engine.connect() as connection:
        loop = response_job_loop(
            engine,
            tmp_path,
            _response_sql_work(connection, registered),
            kind=response_kind(heartbeat_seconds=0.2),
        )
        running = started_thread(loop.run_once)
        try:
            assert registered.wait(30)
            (job,) = client.get(f"/api/experiments/{experiment_id}/response-jobs").json()["jobs"]
            cancelled = client.post(
                f"/api/response-jobs/{job['id']}/cancel",
                headers={"Idempotency-Key": "cancel-registered", "If-Match": job["etag"]},
            )
            assert cancelled.status_code == 200, cancelled.text
        finally:
            running.join(30)
        assert not running.is_alive()
        with pytest.raises(DBAPIError):
            connection.execute(text("SELECT 1"))
    assert len(seen) == 1
    _assert_cancelled(engine)


def test_stopping_the_worker_during_registered_sql_work_ends_the_backend(
    responses, monkeypatch, tmp_path
):
    client, engine, _, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=1)
    registered, stopping, seen = Event(), Event(), []
    _prove_absence_before_release(monkeypatch, engine, seen)
    with engine.connect() as connection:
        loop = response_job_loop(engine, tmp_path, _response_sql_work(connection, registered))
        running = started_thread(loop.run_until_stopped, stopping, poll_seconds=0.05)
        try:
            assert registered.wait(30)
            assert backend_alive(engine, **_identity(response_job(engine)[1]))
        finally:
            stopping.set()
            running.join(30)
        assert not running.is_alive()
        with pytest.raises(DBAPIError):
            connection.execute(text("SELECT 1"))
    assert len(seen) == 1
    _assert_requeued_as_worker_stopped(engine)


def test_cancelling_a_job_blocked_in_one_statement_cancels_that_statement(
    responses, monkeypatch, tmp_path
):
    client, engine, _, catalogue = responses
    experiment_id = _queued_jobs(client, engine, catalogue, runs=1)
    registered, ended, seen = Event(), [], []
    _prove_absence_before_release(monkeypatch, engine, seen)
    with engine.connect() as connection:
        pid = _backend_pid(connection)
        loop = response_job_loop(
            engine,
            tmp_path,
            _blocked_response_work(connection, registered, ended),
            kind=response_kind(heartbeat_seconds=0.2),
        )
        running = started_thread(loop.run_once)
        try:
            _wait_until_sleeping(engine, pid)
            _cancel_only_job(client, experiment_id)
            cancelled_at = monotonic()
        finally:
            running.join(30)
        assert monotonic() - cancelled_at < 10
        _assert_disconnected(connection)
    assert ended == ["57014"]
    assert len(seen) == 1
    _assert_cancelled(engine)


def test_stopping_the_worker_cancels_the_statement_a_job_is_blocked_in(
    responses, monkeypatch, tmp_path
):
    client, engine, _, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=1)
    registered, stopping, ended, seen = Event(), Event(), [], []
    _prove_absence_before_release(monkeypatch, engine, seen)
    with engine.connect() as connection:
        pid = _backend_pid(connection)
        loop = response_job_loop(
            engine, tmp_path, _blocked_response_work(connection, registered, ended)
        )
        running = started_thread(loop.run_until_stopped, stopping, poll_seconds=0.05)
        try:
            _wait_until_sleeping(engine, pid)
        finally:
            stopping.set()
            stopped_at = monotonic()
            running.join(30)
        assert monotonic() - stopped_at < 10
        _assert_disconnected(connection)
    assert ended == ["57014"]
    assert len(seen) == 1
    _assert_requeued_as_worker_stopped(engine)


def test_cancelling_a_preview_blocked_in_one_statement_cancels_that_statement(previewable):
    engine = previewable.engine
    _admit(previewable)
    registered, ended = Event(), []
    with engine.connect() as connection:
        pid = _backend_pid(connection)
        body = _blocked_sql_work(
            _preview_guard, connection, registered, _job_refused, "preview_busy", ended
        )
        loop = preview_loop(engine, None, body)
        running = started_thread(loop.run_once)
        try:
            _wait_until_sleeping(engine, pid)
            job = preview_job(engine)
            identity = _identity(job)
            with Session(engine) as db:
                cancel_preview(db, job.workspace_id, job.id)
                db.commit()
            cancelled_at = monotonic()
        finally:
            running.join(30)
        assert monotonic() - cancelled_at < 5
        _assert_disconnected(connection)
    assert ended == ["57014"]
    assert not backend_alive(engine, **identity)
    _assert_preview_cancelled(engine)


def test_a_statement_started_after_the_cancel_ends_with_its_backend_after_the_grace(
    responses, monkeypatch, tmp_path
):
    client, engine, _, catalogue = responses
    experiment_id = _queued_jobs(client, engine, catalogue, runs=1)
    registered, cancel_sent, ended, seen = Event(), Event(), [], []
    _prove_absence_before_release(monkeypatch, engine, seen)
    _signal_sent_cancels(monkeypatch, cancel_sent)
    with engine.connect() as connection:
        loop = response_job_loop(
            engine,
            tmp_path,
            _blocked_response_work(connection, registered, ended, cancel_sent=cancel_sent),
            kind=response_kind(heartbeat_seconds=0.2),
        )
        running = started_thread(loop.run_once)
        try:
            assert registered.wait(30)
            _cancel_only_job(client, experiment_id)
            cancelled_at = monotonic()
        finally:
            running.join(30)
        assert monotonic() - cancelled_at < 15
    assert ended == ["57P01"]
    assert len(seen) == 1
    _assert_cancelled(engine)


@pytest.mark.core
def test_only_a_confirmed_exit_counts_as_an_absent_backend(guarded_database, monkeypatch):
    """A delivered cancel, or a termination still pending at its limit, is not absence."""
    engine = control_engine(guarded_database.database_url, "backend-control")
    with engine.connect() as first, engine.connect() as second, Session(engine) as db:
        backend = SimpleNamespace(**name_backend(first, "attempt"))
        identity = _identity(backend)
        assert stop_registered_backend(db, backend, terminate=False) is False
        assert backend_alive(engine, **identity)
        with monkeypatch.context() as impatient:
            impatient.setattr(attempt_updates, "TERMINATE_WAIT_SECONDS", 0.001)
            assert stop_registered_backend(db, backend, terminate=True) is False
        wait_until(lambda: not backend_alive(engine, **identity))
        assert stop_registered_backend(db, backend, terminate=False) is True
        _assert_disconnected(first)

        terminated = SimpleNamespace(**name_backend(second, "attempt"))
        assert stop_registered_backend(db, terminated, terminate=True) is True
        assert not backend_alive(engine, **_identity(terminated))
        _assert_disconnected(second)
