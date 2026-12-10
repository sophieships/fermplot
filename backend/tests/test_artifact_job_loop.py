"""Artifact materialization runs as a job kind on the worker's loop, reaper and allowance."""

from contextlib import suppress
from dataclasses import replace
from datetime import timedelta
from functools import partial
from threading import Event
from uuid import UUID

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID, membership_id
from app.models.domain import (
    Artifact,
    ArtifactMaterialization,
    ArtifactMaterializationRequest,
    AuditLog,
    Job,
    ScientificPreparationAdmission,
    WorkspaceMembership,
)
from app.services import artifact_requests
from app.workers import artifact_control, job_backends, job_queue
from app.workers.artifact_control import ARTIFACT_KIND, run_attempt
from app.workers.attempt_updates import control_engine
from app.workers.job_loop import KindLoop
from app.workers.job_queue import JobRefused, transact
from tests.artifact_fixtures import (
    _async_refresh,
    _created_artifact,
    _database_url,
    _detail,
    _timeseries_spec,
    cancel_request,
    claim_materialization,
    materialize,
)
from tests.artifact_fixtures import series_study as series_study
from tests.response_fixtures import started_thread

pytestmark = [pytest.mark.core, pytest.mark.integration]

_CLAIM_STAMPS = ("claimed_at", "lease_expires_at", "sql_deadline_at", "wall_deadline_at")


def _queued(study) -> tuple[UUID, UUID]:
    artifact_id = _created_artifact(study, _timeseries_spec(study))
    accepted = _async_refresh(study, artifact_id)
    assert accepted.status_code == 202, accepted.text
    return artifact_id, UUID(accepted.json()["result"]["id"])


def _loop(study, body=None) -> KindLoop:
    """Return the worker's loop for the real kind, with a quick heartbeat."""
    kind = replace(
        ARTIFACT_KIND,
        body=body or partial(run_attempt, database_url=_database_url(study.engine)),
        policy=replace(ARTIFACT_KIND.policy, heartbeat_seconds=0.05),
    )
    return KindLoop(study.engine, kind, exit_process=lambda _code: None)


def _waiting(started: Event):
    def body(_claim, *, stop, wall_deadline_monotonic):
        started.set()
        assert stop.wait(60)
        raise JobRefused("internal_error")

    return body


def _read(study, request_id) -> dict:
    read = study.client.get(f"/api/artifact-materialization-requests/{request_id}")
    assert read.status_code == 200, read.text
    return read.json()


def _slots(engine) -> list[UUID]:
    with Session(engine) as db:
        return list(
            db.scalars(
                select(ScientificPreparationAdmission.job_id).where(
                    ScientificPreparationAdmission.job_id.is_not(None),
                    ScientificPreparationAdmission.finished_at.is_(None),
                )
            )
        )


def _moves(engine, request_id) -> list[tuple]:
    with Session(engine) as db:
        rows = db.execute(
            select(AuditLog.before_json, AuditLog.after_json)
            .where(
                AuditLog.target_type == "artifact_request",
                AuditLog.target_id == str(request_id),
                AuditLog.actor == "job-worker",
            )
            .order_by(AuditLog.id)
        ).all()
    moves = []
    for _, after in rows:
        assert after is not None
        moves.append((after["state"], after["attempt_outcome"]))
    return moves


def _lapse(backdate_row, request_id):
    backdate_row("jobs", request_id, timedelta(seconds=121), *_CLAIM_STAMPS)


def _refused(_claim, *, stop, wall_deadline_monotonic):
    raise JobRefused("internal_error")


def test_the_loop_runs_a_request_to_its_published_materialization(series_study):
    artifact_id, request_id = _queued(series_study)
    loop = _loop(series_study)

    assert loop.run_once() is True
    assert loop.run_once() is False

    read = _read(series_study, request_id)
    assert (read["state"], read["attempt_count"]) == ("succeeded", 1)
    detail = _detail(series_study, artifact_id)
    assert detail["head_materialization"]["id"] == read["materialization_id"]
    assert _slots(series_study.engine) == []
    with Session(series_study.engine) as db:
        job = db.get_one(Job, request_id)
        assert (job.lease_token, job.backend_pid) == (None, None)


def test_the_loop_refuses_a_request_after_its_actor_loses_membership(series_study):
    artifact_id, request_id = _queued(series_study)
    head = _detail(series_study, artifact_id)["head_materialization"]["id"]
    with Session(series_study.engine) as db:
        membership = db.get_one(
            WorkspaceMembership, membership_id(series_study.actor.id, DEVELOPMENT_SANDBOX_ID)
        )
        membership.is_active = False
        db.commit()

    assert _loop(series_study).run_once() is True

    with Session(series_study.engine) as db:
        job = db.get_one(Job, request_id)
        request = db.get_one(ArtifactMaterializationRequest, request_id)
        artifact = db.get_one(Artifact, artifact_id)
        assert (job.state, job.error_code) == ("failed", "authority_revoked")
        assert request.materialization_id is None
        assert str(artifact.head_materialization_id) == head
    assert _slots(series_study.engine) == []


@pytest.mark.parametrize(
    ("body", "state"), [(None, "succeeded"), (_refused, "failed")], ids=["succeeded", "failed"]
)
def test_each_audit_row_of_a_job_names_the_principal_and_receipt_that_queued_it(
    series_study, body, state
):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    accepted = _async_refresh(series_study, artifact_id)
    assert accepted.status_code == 202, accepted.text
    request_id = accepted.json()["result"]["id"]
    queued_by = (series_study.actor.id, UUID(accepted.headers["Command-Receipt-ID"]))

    assert _loop(series_study, body).run_once() is True

    assert _read(series_study, request_id)["state"] == state
    with Session(series_study.engine) as db:
        rows = db.execute(
            select(AuditLog.after_json, AuditLog.principal_id, AuditLog.receipt_id)
            .where(AuditLog.request_id == f"worker:{request_id}")
            .order_by(AuditLog.id)
        ).all()
    assert len(rows) == 1
    ((after, principal, receipt),) = rows
    assert after is not None
    assert (after["state"], principal, receipt) == (state, *queued_by)


def test_a_cancelled_queued_request_is_never_run(series_study):
    _, request_id = _queued(series_study)
    cancel_request(series_study, request_id)

    assert _loop(series_study).run_once() is False
    assert _read(series_study, request_id)["state"] == "cancelled"


def test_cancelling_a_running_request_stops_its_body_and_publishes_nothing(series_study):
    artifact_id, request_id = _queued(series_study)
    head = _detail(series_study, artifact_id)["head_materialization"]["id"]
    started = Event()
    running = started_thread(_loop(series_study, _waiting(started)).run_once)
    try:
        assert started.wait(30)
        cancel_request(series_study, request_id)
    finally:
        running.join(60)

    assert not running.is_alive()
    read = _read(series_study, request_id)
    assert (read["state"], read["materialization_id"]) == ("cancelled", None)
    assert _moves(series_study.engine, request_id) == [("cancelled", "cancelled")]
    assert _detail(series_study, artifact_id)["head_materialization"]["id"] == head
    assert _slots(series_study.engine) == []


def test_a_stopping_worker_requeues_its_request_and_another_loop_completes_it(series_study):
    _, request_id = _queued(series_study)
    started, stopping = Event(), Event()
    stopped = _loop(series_study, _waiting(started))
    running = started_thread(stopped.run_until_stopped, stopping, poll_seconds=0.05)
    try:
        assert started.wait(30)
    finally:
        stopping.set()
        running.join(60)

    assert not running.is_alive()
    read = _read(series_study, request_id)
    assert (read["state"], read["attempt_count"]) == ("queued", 1)
    assert _moves(series_study.engine, request_id) == [("queued", "worker_stopped")]
    assert _slots(series_study.engine) == []

    assert _loop(series_study).run_once() is True
    read = _read(series_study, request_id)
    assert (read["state"], read["attempt_count"]) == ("succeeded", 2)


def test_a_lapsed_lease_is_reaped_and_retried_until_the_attempt_limit_fails_it(
    series_study, backdate_row
):
    engine = series_study.engine
    _, request_id = _queued(series_study)
    states = []
    for _ in range(3):
        claim = claim_materialization(engine)
        _lapse(backdate_row, request_id)
        assert transact(engine, partial(job_queue.reap, running={claim.token})) == 0
        assert transact(engine, job_queue.reap) == 1
        states.append(_read(series_study, request_id)["state"])

    assert states == ["queued", "queued", "failed"]
    read = _read(series_study, request_id)
    assert (read["failure_code"], read["attempt_count"]) == ("lease_expired", 3)
    assert _moves(engine, request_id) == [
        ("queued", "lease_expired"),
        ("queued", "lease_expired"),
        ("failed", "lease_expired"),
    ]
    assert claim_materialization(engine) is None


def test_a_claim_holds_its_preparation_slot_until_an_unconfirmed_backend_is_gone(
    series_study, backdate_row, monkeypatch
):
    engine = series_study.engine
    _, request_id = _queued(series_study)
    science = control_engine(_database_url(engine), "fermplot-artifact-unconfirmed")
    connection = science.connect()

    def body(claim, *, stop, wall_deadline_monotonic):
        assert _slots(engine) == [request_id]
        assert transact(
            engine,
            lambda db: job_backends.register_backend(
                db, claim, connection, "fermplot-artifact-unconfirmed"
            ),
        )
        raise JobRefused("busy_contention")

    monkeypatch.setattr(job_backends, "stop_backend", lambda *_args, **_kwargs: False)
    try:
        assert _loop(series_study, body).run_once() is True
        assert _read(series_study, request_id)["state"] == "running"
        assert _slots(engine) == [request_id]

        _lapse(backdate_row, request_id)
        assert transact(engine, job_queue.reap) == 1
    finally:
        # The reaper terminated this backend, so closing its client side reports that.
        with suppress(OperationalError):
            connection.close()
        science.dispose()

    assert _read(series_study, request_id)["state"] == "queued"
    assert _slots(engine) == []
    with engine.connect() as reader:
        assert (
            reader.execute(
                text(
                    "SELECT count(*) FROM pg_stat_activity"
                    " WHERE application_name = 'fermplot-artifact-unconfirmed'"
                )
            ).scalar_one()
            == 0
        )


def test_a_request_command_that_rolls_back_leaves_neither_request_nor_job(
    series_study, monkeypatch
):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))

    def refuse(*_args, **_kwargs):
        raise RuntimeError("the command fails after it staged its job")

    with monkeypatch.context() as patch:
        patch.setattr(artifact_requests, "log_event", refuse)
        with pytest.raises(RuntimeError):
            _async_refresh(series_study, artifact_id)

    with Session(series_study.engine) as db:
        assert db.query(Job).count() == 0
        assert db.query(ArtifactMaterializationRequest).count() == 0
    assert _async_refresh(series_study, artifact_id).status_code == 202
    with Session(series_study.engine) as db:
        assert db.query(Job).count() == db.query(ArtifactMaterializationRequest).count() == 1
        assert db.query(ArtifactMaterialization).count() == 1


def test_publication_starts_after_the_job_forgets_its_snapshot_backend(series_study, monkeypatch):
    _queued(series_study)
    registered = []
    publish = artifact_control.publish_materialization

    def observed(db, claim, prepared):
        with Session(series_study.engine) as other:
            job = other.get(Job, claim.job_id)
            registered.append((job.backend_pid, job.backend_start, job.backend_application_name))
        return publish(db, claim, prepared)

    monkeypatch.setattr(artifact_control, "publish_materialization", observed)
    claim = claim_materialization(series_study.engine)

    assert materialize(claim, series_study.engine) is None
    assert registered == [(None, None, None)]
