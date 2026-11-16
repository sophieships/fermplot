"""Job threads register the SQL backend their work uses and leave none behind."""

from functools import partial
from threading import Event
from time import monotonic

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.models.domain import (
    ArtifactMaterialization,
    ArtifactMaterializationAttempt,
    ArtifactMaterializationRequest,
    ResponseJobAttempt,
    ScientificPreviewAttempt,
)
from app.schemas.response_preview import PreviewChildFailure
from app.services.response_preview import cancel_preview
from app.workers import artifact_child, job_consumers
from app.workers.artifact_control import PUBLISHED
from app.workers.job_consumers import ARTIFACT_CONSUMER
from app.workers.job_threads import AttemptLoop, PreviewLoop
from app.workers.preview_control import PreviewGuard
from app.workers.response_control import AttemptRefused, ResponseAttemptGuard, control_engine
from tests.artifact_fixtures import (
    _async_refresh,
    _created_artifact,
    _database_url,
    _detail,
    _timeseries_spec,
)
from tests.artifact_fixtures import series_study as series_study
from tests.preview_fixtures import _admit
from tests.preview_fixtures import previewable as previewable
from tests.response_fixtures import (
    HOST,
    _queued_jobs,
    backend_alive,
    response_attempts,
    response_job,
    response_job_loop,
    started_thread,
    wait_until,
)
from tests.response_fixtures import responses as responses

pytestmark = pytest.mark.integration


def _identity(attempt) -> dict:
    return {
        "pid": attempt.backend_pid,
        "started": attempt.backend_start,
        "name": attempt.backend_application_name,
    }


def _registered_sql_work(guard_for, connection, registered: Event, refused, failed):
    """Return a body that registers ``connection`` and runs SQL on it until refused.

    The connection belongs to the test and outlives the body, so only the loop's own
    backend stop can end it. The registration is committed, so the name outlasts a
    cancelled statement as a real body's connect-time name does. Like the real bodies, it
    returns ``failed`` when the database ends a statement.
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
        except AttemptRefused as exc:
            return refused(exc.code)
        except DBAPIError:
            return failed
        finally:
            control.dispose()

    return body


def _response_sql_work(connection, registered: Event):
    return _registered_sql_work(
        ResponseAttemptGuard, connection, registered,
        lambda code: {"outcome": "failed", "code": code, "transient": False},
        {"outcome": "failed", "code": "internal_error", "transient": False},
    )


def _blocked_sql_work(
    guard_for, connection, registered: Event, refused, failed, ended: list,
    *, cancel_sent: Event | None = None,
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
        except AttemptRefused as exc:
            return refused(exc.code)
        except DBAPIError as exc:
            ended.append(exc.orig.sqlstate)
        finally:
            control.dispose()
        return failed

    return body


def _blocked_response_work(connection, registered: Event, ended: list, **options):
    return _blocked_sql_work(
        ResponseAttemptGuard, connection, registered,
        lambda code: {"outcome": "failed", "code": code, "transient": False},
        {"outcome": "failed", "code": "internal_error", "transient": False},
        ended, **options,
    )


def _backend_pid(connection) -> int:
    pid = connection.execute(text("SELECT pg_backend_pid()")).scalar_one()
    connection.commit()
    return pid


def _wait_until_sleeping(engine, pid: int) -> None:
    def sleeping() -> bool:
        with Session(engine) as db:
            return db.scalar(
                text("SELECT wait_event FROM pg_stat_activity WHERE pid = :pid"), {"pid": pid}
            ) == "PgSleep"

    wait_until(sleeping)


def _assert_disconnected(connection) -> None:
    with pytest.raises(DBAPIError) as failed:
        connection.execute(text("SELECT 1"))
    assert failed.value.connection_invalidated


def _signal_sent_cancels(monkeypatch, sent: Event) -> None:
    original = job_consumers.stop_registered_backend

    def stop(db, attempt, *, terminate):
        confirmed = original(db, attempt, terminate=terminate)
        if not terminate:
            sent.set()
        return confirmed

    monkeypatch.setattr(job_consumers, "stop_registered_backend", stop)


def _cancel_only_job(client, experiment_id: str) -> None:
    (job,) = client.get(f"/api/experiments/{experiment_id}/response-jobs").json()["jobs"]
    cancelled = client.post(
        f"/api/response-jobs/{job['id']}/cancel",
        headers={"Idempotency-Key": "cancel-blocked", "If-Match": job["etag"]},
    )
    assert cancelled.status_code == 200, cancelled.text


def _prove_absence_before_release(monkeypatch, engine, seen: list):
    original = job_consumers.finalize_attempt

    def finalize(db, **kwargs):
        with Session(engine) as reader:
            attempt = reader.get(ResponseJobAttempt, kwargs["attempt_id"])
            assert attempt.released_at is None and attempt.backend_pid is not None
            identity = _identity(attempt)
        assert not backend_alive(engine, **identity)
        seen.append(identity)
        return original(db, **kwargs)

    monkeypatch.setattr(job_consumers, "finalize_attempt", finalize)


@pytest.mark.core
def test_artifact_work_registers_its_backend_and_leaves_none_behind(series_study):
    engine = series_study.engine
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    head = _detail(series_study, artifact_id)["head_materialization"]["id"]
    _async_refresh(series_study, artifact_id)
    loop = AttemptLoop(
        engine, host=HOST, start_ticks=0, consumer=ARTIFACT_CONSUMER,
        body=partial(artifact_child.run_attempt, database_url=_database_url(engine)),
    )

    def registered():
        with Session(engine) as db:
            attempt = db.scalars(select(ArtifactMaterializationAttempt)).one_or_none()
            return attempt is not None and attempt.backend_pid is not None and attempt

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
        recorded = db.scalars(select(ArtifactMaterializationAttempt)).one()
        assert recorded.terminal_reason != PUBLISHED
        assert recorded.backend_pid is None and recorded.backend_start is None
        assert recorded.backend_application_name is None
        assert recorded.released_at is not None
        assert db.query(ArtifactMaterialization).count() == 1
        assert db.scalars(select(ArtifactMaterializationRequest)).one().materialization_id is None
    assert _detail(series_study, artifact_id)["head_materialization"]["id"] == head


def test_cancelling_running_preview_work_ends_its_backend_and_releases_without_payload(
    previewable,
):
    engine = previewable.engine
    _admit(previewable)
    registered = Event()
    with engine.connect() as connection:
        body = _registered_sql_work(
            PreviewGuard, connection, registered,
            lambda code: PreviewChildFailure(code=code), PreviewChildFailure(code="preview_busy"),
        )
        loop = PreviewLoop(engine, host=HOST, start_ticks=0, body=body)
        running = started_thread(loop.run_once)
        try:
            assert registered.wait(30)
            with Session(engine) as db:
                preview = db.scalars(select(ScientificPreviewAttempt)).one()
                preview_id, identity = preview.id, _identity(preview)
                assert backend_alive(engine, **identity)
                cancel_preview(db, preview_id, preview.token)
                db.commit()
        finally:
            running.join(30)
        assert not running.is_alive()
        with pytest.raises(DBAPIError):
            connection.execute(text("SELECT 1"))
    assert not backend_alive(engine, **identity)
    with Session(engine) as db:
        final = db.get(ScientificPreviewAttempt, preview_id)
    assert final.terminal_reason == "preview_cancelled"
    assert final.exit_confirmed_at is not None and final.released_at is not None
    assert final.backend_pid is None and final.payload is None


def test_cancelling_a_job_proves_its_backend_absent_before_release(
    responses, monkeypatch, tmp_path
):
    client, engine, _, catalogue = responses
    experiment_id = _queued_jobs(client, engine, catalogue, runs=1)
    registered, seen = Event(), []
    _prove_absence_before_release(monkeypatch, engine, seen)
    with engine.connect() as connection:
        loop = response_job_loop(
            engine, tmp_path, _response_sql_work(connection, registered), heartbeat_seconds=0.2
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
    (attempt,) = response_attempts(engine)
    assert attempt.terminal_reason == "cancelled"
    assert attempt.released_at is not None and attempt.backend_pid is None
    assert response_job(engine).state == "cancelled"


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
            assert backend_alive(engine, **_identity(response_attempts(engine)[0]))
        finally:
            stopping.set()
            running.join(30)
        assert not running.is_alive()
        with pytest.raises(DBAPIError):
            connection.execute(text("SELECT 1"))
    assert len(seen) == 1
    (attempt,) = response_attempts(engine)
    assert attempt.terminal_reason == "worker_stopped"
    assert attempt.exit_confirmed_at is not None and attempt.released_at is not None
    assert attempt.backend_pid is None
    job = response_job(engine)
    assert (job.state, job.failure_code, job.attempt_count) == ("queued", None, 1)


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
            engine, tmp_path, _blocked_response_work(connection, registered, ended),
            heartbeat_seconds=0.2,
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
    (attempt,) = response_attempts(engine)
    assert attempt.terminal_reason == "cancelled"
    assert attempt.released_at is not None and attempt.backend_pid is None
    assert response_job(engine).state == "cancelled"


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
    (attempt,) = response_attempts(engine)
    assert attempt.terminal_reason == "worker_stopped"
    job = response_job(engine)
    assert (job.state, job.failure_code, job.attempt_count) == ("queued", None, 1)


def test_cancelling_a_preview_blocked_in_one_statement_cancels_that_statement(previewable):
    engine = previewable.engine
    _admit(previewable)
    registered, ended = Event(), []
    with engine.connect() as connection:
        pid = _backend_pid(connection)
        body = _blocked_sql_work(
            PreviewGuard, connection, registered,
            lambda code: PreviewChildFailure(code=code),
            PreviewChildFailure(code="preview_busy"), ended,
        )
        loop = PreviewLoop(engine, host=HOST, start_ticks=0, body=body)
        running = started_thread(loop.run_once)
        try:
            _wait_until_sleeping(engine, pid)
            with Session(engine) as db:
                preview = db.scalars(select(ScientificPreviewAttempt)).one()
                preview_id, identity = preview.id, _identity(preview)
                cancel_preview(db, preview_id, preview.token)
                db.commit()
            cancelled_at = monotonic()
        finally:
            running.join(30)
        assert monotonic() - cancelled_at < 5
        _assert_disconnected(connection)
    assert ended == ["57014"]
    assert not backend_alive(engine, **identity)
    with Session(engine) as db:
        final = db.get(ScientificPreviewAttempt, preview_id)
    assert final.terminal_reason == "preview_cancelled"
    assert final.released_at is not None and final.payload is None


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
            engine, tmp_path,
            _blocked_response_work(connection, registered, ended, cancel_sent=cancel_sent),
            heartbeat_seconds=0.2,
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
    (attempt,) = response_attempts(engine)
    assert attempt.terminal_reason == "cancelled"
    assert response_job(engine).state == "cancelled"
