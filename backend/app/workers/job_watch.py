"""Run one job body on the calling thread with a watch thread and a deadline timer beside it.

The watch renews the job's lease. When the database refuses the job or the worker is
stopping, it sets the body's ``stop``, cancels the registered backend's statement and,
while the body runs on, terminates that backend once each grace period until its absence
is confirmed. A timer of its own ends the process with exit code 70 when the body
outlives its wall deadline by the grace period.
"""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable
from time import monotonic
from typing import Any

from sqlalchemy.exc import DBAPIError

from app.core.attempt_policies import TERMINATE_GRACE_SECONDS
from app.services.command_receipts import CommandBusyError
from app.workers.response_control import PUBLISHED
from app.workers.thread_death import WORKER_FATAL_EXIT_CODE

logger = logging.getLogger(__name__)
WATCH_POLL_SECONDS = 0.2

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
    ) -> None:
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
        renewing = True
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
            elif renewing and monotonic() >= next_beat:
                reason = self._beat()
                if reason == PUBLISHED:
                    renewing = False
                elif reason is not None:
                    self._refuse(reason)
                next_beat = monotonic() + self._heartbeat_seconds

    def _beat(self) -> str | None:
        try:
            return self._heartbeat()
        except (DBAPIError, CommandBusyError):
            logger.warning("Missed a heartbeat; the lease bounds the attempt", exc_info=True)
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
    deadline: float,
    heartbeat: Callable[[], str | None],
    heartbeat_seconds: float,
    stopping: threading.Event,
    stopped_code: str | None,
    stop_backend: StopBackend,
    exit_process: ExitProcess = os._exit,
) -> tuple[Any, str | None]:
    """Call ``body(stop)`` on this thread with a watch beside it.

    Returns the body's result and the refusal the watch recorded, if any. The watch sets
    ``stop`` on a refusal, or with ``stopped_code`` once ``stopping`` is set, and calls
    ``stop_backend(terminate=False)`` at once, then ``stop_backend(terminate=True)`` once
    each grace period the body has not returned in, until that call confirms the backend
    absent. A timer calls ``exit_process(70)`` once ``deadline`` plus the grace period
    has passed.
    """
    watch = _Watch(
        heartbeat=heartbeat,
        heartbeat_seconds=heartbeat_seconds,
        stopping=stopping,
        stopped_code=stopped_code,
        stop_backend=stop_backend,
    )
    name = threading.current_thread().name
    watcher = threading.Thread(target=watch.run, name=f"{name}-watch")
    # A timer of its own, so a heartbeat blocked on a dead connection cannot hold the
    # overrun back; it stays armed until the watch has returned for the same reason.
    backstop = threading.Timer(
        max(deadline + TERMINATE_GRACE_SECONDS - monotonic(), 0), _end_overrun, (exit_process,)
    )
    backstop.name = f"{name}-backstop"
    backstop.daemon = True
    backstop.start()
    watcher.start()
    try:
        return body(watch.stop), watch.refusal
    finally:
        watch.done.set()
        watcher.join()
        backstop.cancel()
