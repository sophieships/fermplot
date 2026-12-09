"""Run one job body on the calling thread with a watch thread and a deadline timer beside it.

The watch renews the job's lease. When the database refuses the job or the worker is
stopping, it sets the body's ``stop``, cancels the registered backend's statement and,
while the body runs on, terminates that backend once each grace period until its absence
is confirmed. When the job has a wall deadline, a timer of its own ends the process with
exit code 70 once the body outlives it by the grace period. A job with no wall deadline
ends the process the same way when its watch has not returned shortly after its body.
"""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable
from contextvars import copy_context
from time import monotonic
from typing import Any

from sqlalchemy.exc import DBAPIError

from app.core.attempt_policies import TERMINATE_GRACE_SECONDS
from app.services.command_transactions import CommandBusyError
from app.workers.thread_death import WORKER_FATAL_EXIT_CODE

logger = logging.getLogger(__name__)
WATCH_POLL_SECONDS = 0.2
# One watch pass is one heartbeat or one backend stop, each a control write that its
# statement timeout ends within the grace period; twice that is a blocked connection.
WATCH_JOIN_SECONDS = 2 * TERMINATE_GRACE_SECONDS

type ExitProcess = Callable[[int], object]
type StopBackend = Callable[..., bool]


class _Watch:
    """Renew one running job and refuse it on the database's word or a stop."""

    def __init__(
        self,
        *,
        heartbeat: Callable[[], str | None],
        heartbeat_seconds: float,
        stopping: threading.Event,
        stopped_code: str | None,
        stop_backend: StopBackend,
        end_on_failed_heartbeat: ExitProcess | None,
    ) -> None:
        self._end_on_failed_heartbeat = end_on_failed_heartbeat
        self._heartbeat = heartbeat
        self._heartbeat_seconds = heartbeat_seconds
        self._stopping = stopping
        self._stopped_code = stopped_code
        self._stop_backend = stop_backend
        self._terminate_at: float | None = None
        self.stop = threading.Event()
        self.done = threading.Event()
        self.refusal: str | None = None

    def run(self) -> None:
        next_beat = monotonic()
        while not self.done.wait(WATCH_POLL_SECONDS):
            if self.refusal is not None:
                if self._terminate_at is not None and monotonic() >= self._terminate_at:
                    confirmed = self._stop_backend(terminate=True)
                    self._terminate_at = (
                        None if confirmed else monotonic() + TERMINATE_GRACE_SECONDS
                    )
                continue
            if self._stopped_code is not None and self._stopping.is_set():
                self._refuse(self._stopped_code)
            elif monotonic() >= next_beat:
                reason = self._beat()
                if reason is not None:
                    self._refuse(reason)
                next_beat = monotonic() + self._heartbeat_seconds

    def _beat(self) -> str | None:
        try:
            return self._heartbeat()
        except (DBAPIError, CommandBusyError):
            if self._end_on_failed_heartbeat is not None:
                logger.critical("A heartbeat failed; ending the worker", exc_info=True)
                self._end_on_failed_heartbeat(WORKER_FATAL_EXIT_CODE)
            logger.warning("Missed a heartbeat; the lease bounds the job", exc_info=True)
            return None

    def _refuse(self, reason: str) -> None:
        self.refusal = reason
        self.stop.set()
        # A cancel reaching an idle backend is dropped, so a statement the body starts
        # after it would run on; terminating once the grace has passed ends that one too.
        self._terminate_at = monotonic() + TERMINATE_GRACE_SECONDS
        self._stop_backend(terminate=False)


def _end_overrun(exit_process: ExitProcess) -> None:
    logger.critical(
        "A job outlived its wall deadline by %s s; ending the worker", TERMINATE_GRACE_SECONDS
    )
    exit_process(WORKER_FATAL_EXIT_CODE)


def run_watched(
    body: Callable[[threading.Event], Any],
    *,
    deadline: float | None,
    heartbeat: Callable[[], str | None],
    heartbeat_seconds: float,
    stopping: threading.Event,
    stopped_code: str | None,
    stop_backend: StopBackend,
    exit_process: ExitProcess = os._exit,
    heartbeat_failure_exits: bool = False,
) -> tuple[Any, str | None]:
    """Call ``body(stop)`` on this thread with a watch beside it.

    Returns the body's result and the refusal the watch recorded, if any. The watch sets
    ``stop`` on a refusal, or with ``stopped_code`` once ``stopping`` is set, and calls
    ``stop_backend(terminate=False)`` at once, then ``stop_backend(terminate=True)`` once
    each grace period the body has not returned in, until that call confirms the backend
    absent. Unless ``deadline`` is None, a timer calls ``exit_process(70)`` once it plus
    the grace period has passed. With no deadline, ``exit_process(70)`` is called when the
    watch has not returned ``WATCH_JOIN_SECONDS`` after the body. With
    ``heartbeat_failure_exits``, a heartbeat that raises calls ``exit_process(70)``;
    otherwise it is a missed heartbeat.
    """
    watch = _Watch(
        heartbeat=heartbeat,
        heartbeat_seconds=heartbeat_seconds,
        stopping=stopping,
        stopped_code=stopped_code,
        stop_backend=stop_backend,
        end_on_failed_heartbeat=exit_process if heartbeat_failure_exits else None,
    )
    name = threading.current_thread().name
    watcher = threading.Thread(target=copy_context().run, args=(watch.run,), name=f"{name}-watch")
    # A timer of its own, so a heartbeat blocked on a dead connection cannot hold the
    # overrun back; it stays armed until the watch has returned for the same reason.
    backstop = None
    if deadline is not None:
        backstop = threading.Timer(
            max(deadline + TERMINATE_GRACE_SECONDS - monotonic(), 0),
            copy_context().run,
            (_end_overrun, exit_process),
        )
        backstop.name = f"{name}-backstop"
        backstop.daemon = True
        backstop.start()
    watcher.start()
    try:
        return body(watch.stop), watch.refusal
    finally:
        watch.done.set()
        if backstop is not None:
            watcher.join()
            backstop.cancel()
        else:
            watcher.join(WATCH_JOIN_SECONDS)
            if watcher.is_alive():
                logger.critical(
                    "A job's watch did not return within %s s of its body; ending the worker",
                    WATCH_JOIN_SECONDS,
                )
                exit_process(WORKER_FATAL_EXIT_CODE)
