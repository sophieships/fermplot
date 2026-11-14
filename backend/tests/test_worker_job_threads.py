"""Response, preview and artifact jobs run as calls on the worker's threads, and its reaper."""

from dataclasses import replace
from datetime import timedelta
from functools import partial
from threading import Event
from time import monotonic
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.attempt_policies import FAMILY_POLICIES
from app.kernel.refusals import Refusal
from app.models.domain import (
    ArtifactMaterializationAttempt,
    ArtifactMaterializationRequest,
    ResponseJobAttempt,
    ScientificPreviewAttempt,
)
from app.schemas.response_preview import PreviewChildFailure
from app.services import response_preview
from app.workers import artifact_child, preview_child
from app.workers.job_consumers import ARTIFACT_CONSUMER
from app.workers.job_threads import AttemptLoop, PreviewLoop
from app.workers.response_watchdog import ResponseWatchdog
from tests.artifact_fixtures import (
    _async_refresh,
    _created_artifact,
    _database_url,
    _timeseries_spec,
)
from tests.artifact_fixtures import series_study as series_study
from tests.preview_fixtures import _admit, _post
from tests.preview_fixtures import previewable as previewable
from tests.response_fixtures import (
    HOST,
    _queued_jobs,
    claimed_job,
    computing_job,
    response_attempts,
    response_job,
    response_job_loop,
    retained_allowance,
    started_thread,
)
from tests.response_fixtures import backdate_attempt as backdate_attempt
from tests.response_fixtures import responses as responses

pytestmark = pytest.mark.integration


def test_a_job_past_its_wall_deadline_fails_deadline_exceeded_and_frees_its_slot(
    responses, tmp_path
):
    client, engine, _, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=1)
    loop = response_job_loop(
        engine, tmp_path, computing_job(engine, Event()),
        sql_deadline_seconds=1, wall_deadline_seconds=2,
    )

    assert loop.run_once()

    (attempt,) = response_attempts(engine)
    assert attempt.terminal_reason == "deadline_exceeded"
    assert attempt.exit_confirmed_at is not None and attempt.released_at is not None
    job = response_job(engine)
    assert (job.state, job.failure_code, job.attempt_count) == ("failed", "deadline_exceeded", 1)


def test_a_worker_that_dies_after_its_claim_leaves_a_job_the_reaper_frees_for_another_loop(
    responses, backdate_attempt, tmp_path
):
    engine, claimed = claimed_job(responses)
    backdate_attempt(
        ResponseJobAttempt, claimed.attempt_id, timedelta(seconds=claimed.lease_seconds + 1)
    )
    owned = ResponseWatchdog(
        engine, running=lambda attempt_id: attempt_id == claimed.attempt_id
    )
    assert owned.run_once() == 0
    assert response_attempts(engine)[0].released_at is None

    assert ResponseWatchdog(engine).run_once() == 1
    assert response_job(engine).state == "queued"
    retained_allowance(engine, tmp_path)
    assert response_job_loop(engine, tmp_path).run_once()

    first, second = response_attempts(engine)
    assert (first.terminal_reason, second.terminal_reason) == ("lease_expired", "published")
    assert first.released_at is not None and second.released_at is not None
    job = response_job(engine)
    assert (job.state, job.attempt_count) == ("succeeded", 2)


def test_cancelling_a_job_during_computation_ends_it_cancelled(responses, tmp_path):
    client, engine, _, catalogue = responses
    experiment_id = _queued_jobs(client, engine, catalogue, runs=1)
    started = Event()
    loop = response_job_loop(engine, tmp_path, computing_job(engine, started), heartbeat_seconds=0.2)
    running = started_thread(loop.run_once)
    assert started.wait(30)

    (job,) = client.get(f"/api/experiments/{experiment_id}/response-jobs").json()["jobs"]
    cancelled = client.post(
        f"/api/response-jobs/{job['id']}/cancel",
        headers={"Idempotency-Key": "cancel-running", "If-Match": job["etag"]},
    )
    assert cancelled.status_code == 200, cancelled.text
    running.join(30)

    assert not running.is_alive()
    (attempt,) = response_attempts(engine)
    assert attempt.terminal_reason == "cancelled" and attempt.released_at is not None
    assert response_job(engine).state == "cancelled"


def test_another_workers_reaper_leaves_a_cancelled_job_inside_its_lease_to_its_owner(
    responses, tmp_path
):
    client, engine, _, catalogue = responses
    experiment_id = _queued_jobs(client, engine, catalogue, runs=1)
    started, finish = Event(), Event()

    def body(claimed, *, stop, wall_deadline_monotonic):
        started.set()
        assert finish.wait(30)
        return {"outcome": "failed", "code": "cancelled", "transient": False}

    loop = response_job_loop(engine, tmp_path, body, heartbeat_seconds=60)
    running = started_thread(loop.run_once)
    try:
        assert started.wait(30)
        (job,) = client.get(f"/api/experiments/{experiment_id}/response-jobs").json()["jobs"]
        cancelled = client.post(
            f"/api/response-jobs/{job['id']}/cancel",
            headers={"Idempotency-Key": "cancel-elsewhere", "If-Match": job["etag"]},
        )
        assert cancelled.status_code == 200, cancelled.text

        assert ResponseWatchdog(engine).run_once() == 0
        (attempt,) = response_attempts(engine)
        assert attempt.exit_confirmed_at is None and attempt.released_at is None
    finally:
        finish.set()
        running.join(30)

    assert not running.is_alive()
    (attempt,) = response_attempts(engine)
    assert attempt.terminal_reason == "cancelled" and attempt.released_at is not None
    assert response_job(engine).state == "cancelled"


def test_a_preview_the_route_admits_is_answered_by_the_preview_thread(previewable, tmp_path):
    url = previewable.engine.url.render_as_string(hide_password=False)
    loop = PreviewLoop(
        previewable.engine, host=HOST, start_ticks=0,
        body=partial(preview_child.run_preview, database_url=url, storage_root=tmp_path),
    )
    stopping = Event()
    running = started_thread(loop.run_until_stopped, stopping, poll_seconds=0.05)
    try:
        response = _post(previewable)
    finally:
        stopping.set()
        running.join(FAMILY_POLICIES["preview"].wall_deadline_seconds)

    assert response.status_code == 200, response.text
    assert response.json()["kind"] == "response_preview"
    with Session(previewable.engine) as db:
        preview = db.scalars(select(ScientificPreviewAttempt)).one()
    assert preview.terminal_reason == "prepared" and preview.released_at is not None


def test_previews_running_past_their_deadline_still_hold_their_preparation_slots(
    previewable, monkeypatch, tmp_path
):
    monkeypatch.setattr(
        response_preview, "_POLICY", replace(FAMILY_POLICIES["preview"], wall_deadline_seconds=1)
    )
    _admit(previewable, count=2)
    finish = Event()
    overdue = [Event(), Event()]

    def body(index, claim, *, stop, deadline_monotonic):
        stop.wait(max(deadline_monotonic - monotonic(), 0) + 0.2)
        overdue[index].set()
        assert finish.wait(30)
        return PreviewChildFailure(code="preview_deadline_exceeded")

    loops = [
        PreviewLoop(
            previewable.engine, host=HOST, start_ticks=0,
            body=partial(body, index), exit_process=lambda code: None,
        )
        for index in range(2)
    ]
    running = [started_thread(loop.run_once) for loop in loops]
    try:
        assert all(event.wait(30) for event in overdue)
        with pytest.raises(Refusal, match="preparation_concurrency_exceeded"):
            _admit(previewable)
    finally:
        finish.set()
        for thread in running:
            thread.join(30)
    assert not any(thread.is_alive() for thread in running)


def test_an_async_materialization_is_published_by_the_artifact_thread(series_study):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    accepted = _async_refresh(series_study, artifact_id)
    assert accepted.status_code == 202, accepted.text
    loop = AttemptLoop(
        series_study.engine, host=HOST, start_ticks=0, consumer=ARTIFACT_CONSUMER,
        body=partial(artifact_child.run_attempt, database_url=_database_url(series_study.engine)),
    )

    assert loop.run_once()

    with Session(series_study.engine) as db:
        request = db.get(ArtifactMaterializationRequest, UUID(accepted.json()["result"]["id"]))
        attempt = db.scalars(select(ArtifactMaterializationAttempt)).one()
    assert request.state == "succeeded" and request.materialization_id is not None
    assert attempt.terminal_reason == "published" and attempt.released_at is not None
