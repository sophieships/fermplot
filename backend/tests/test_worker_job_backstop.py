"""A job body that outlives its wall deadline by the grace period ends the worker."""

from threading import Event
from time import monotonic

import pytest

from app.core.attempt_policies import TERMINATE_GRACE_SECONDS
from app.workers.job_threads import run_watched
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
        exit_process=exit_process,
    )

    assert exits == [WORKER_FATAL_EXIT_CODE]
    assert monotonic() - started >= TERMINATE_GRACE_SECONDS
    assert (result, refusal) == ("returned", None)


def test_a_refused_heartbeat_sets_stop_and_is_reported():
    def body(stop: Event) -> bool:
        return stop.wait(10)

    result, refusal = run_watched(
        body,
        deadline=monotonic() + 60,
        heartbeat=lambda: "cancelled",
        heartbeat_seconds=60,
        stopping=Event(),
        stopped_code="worker_stopped",
        exit_process=lambda code: None,
    )

    assert (result, refusal) == (True, "cancelled")
