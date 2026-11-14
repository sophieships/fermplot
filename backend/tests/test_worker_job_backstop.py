"""A job body that outlives its wall deadline by the grace period ends the worker."""

from threading import Event
from time import monotonic

import pytest
from sqlalchemy.exc import OperationalError

from app.core.attempt_policies import TERMINATE_GRACE_SECONDS
from app.workers import job_watch
from app.workers.job_watch import run_watched
from app.workers.thread_death import WORKER_FATAL_EXIT_CODE


@pytest.mark.parametrize("heartbeat_blocks", [False, True])
def test_a_body_that_ignores_stop_past_its_deadline_ends_the_process_with_code_70(
    heartbeat_blocks: bool,
):
    exits: list[int] = []
    released = Event()

    def heartbeat() -> None:
        if heartbeat_blocks:
            released.wait(30)

    def stuck(stop: Event) -> str:
        released.wait(30)
        return "returned"

    def exit_process(code: int) -> None:
        exits.append(code)
        released.set()

    started = monotonic()
    result, refusal = run_watched(
        stuck,
        deadline=started,
        heartbeat=heartbeat,
        heartbeat_seconds=60,
        stopping=Event(),
        stopped_code="worker_stopped",
        stop_backend=lambda **_: None,
        exit_process=exit_process,
    )

    assert exits == [WORKER_FATAL_EXIT_CODE]
    assert monotonic() - started >= TERMINATE_GRACE_SECONDS
    assert (result, refusal) == ("returned", None)


def test_a_refused_heartbeat_sets_stop_cancels_the_backend_and_is_reported():
    stops: list[bool] = []

    def body(stop: Event) -> bool:
        return stop.wait(10)

    result, refusal = run_watched(
        body,
        deadline=monotonic() + 60,
        heartbeat=lambda: "cancelled",
        heartbeat_seconds=60,
        stopping=Event(),
        stopped_code="worker_stopped",
        stop_backend=lambda *, terminate: stops.append(terminate),
        exit_process=lambda code: None,
    )

    assert (result, refusal) == (True, "cancelled")
    assert stops == [False]


@pytest.mark.parametrize("confirmations", [[True], [False, True]])
def test_a_refused_body_has_its_backend_terminated_each_grace_until_confirmed(
    monkeypatch, confirmations: list[bool]
):
    monkeypatch.setattr(job_watch, "TERMINATE_GRACE_SECONDS", 0.3)
    stops: list[bool] = []
    answers = iter(confirmations)
    confirmed = Event()

    def stop_backend(*, terminate: bool) -> bool:
        stops.append(terminate)
        if not terminate:
            return False
        answer = next(answers)
        if answer:
            confirmed.set()
        return answer

    result, refusal = run_watched(
        lambda stop: stop.wait(10) and confirmed.wait(10),
        deadline=monotonic() + 60,
        heartbeat=lambda: "cancelled",
        heartbeat_seconds=60,
        stopping=Event(),
        stopped_code="worker_stopped",
        stop_backend=stop_backend,
        exit_process=lambda code: None,
    )

    assert (result, refusal) == (True, "cancelled")
    assert stops == [False, *[True] * len(confirmations)]


def test_a_heartbeat_the_database_cannot_answer_is_a_missed_beat():
    beats: list[int] = []

    def heartbeat() -> None:
        beats.append(1)
        raise OperationalError("UPDATE response_job_attempts", {}, Exception("lock timeout"))

    result, refusal = run_watched(
        lambda stop: stop.wait(1),
        deadline=monotonic() + 60,
        heartbeat=heartbeat,
        heartbeat_seconds=0.2,
        stopping=Event(),
        stopped_code="worker_stopped",
        stop_backend=lambda **_: None,
        exit_process=lambda code: None,
    )

    assert len(beats) > 1
    assert (result, refusal) == (False, None)
