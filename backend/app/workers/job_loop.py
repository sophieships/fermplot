"""The loop every worker job thread runs, and the loop and reaper of registered job kinds.

A kind's loop claims one job at a time and calls its body in this process under
``run_watched``. The reaper recovers previews and jobs that no loop of this process is
running.
"""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable
from datetime import datetime, timedelta
from functools import partial
from time import monotonic
from typing import Any
from uuid import UUID

from sqlalchemy import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.clock import database_now
from app.workers import job_queue
from app.workers.job_kinds import JobKind
from app.workers.job_queue import CONTROL_FAULTS, JobClaim, JobRefused, transact
from app.workers.job_watch import ExitProcess, run_watched
from app.workers.process_identity import HostIdentity
from app.workers.preview_watchdog import PreviewWatchdog

logger = logging.getLogger(__name__)
WORKER_STOPPED = "worker_stopped"


class JobLoop:
    """The loop, deadline and running claim that job kinds and previews share."""

    current: UUID | None = None
    run_once: Callable[[], bool]

    def __init__(
        self,
        engine: Engine,
        *,
        host: HostIdentity,
        start_ticks: int,
        body: Callable[..., Any],
        exit_process: ExitProcess = os._exit,
    ) -> None:
        self._engine = engine
        self._host = host
        self._start_ticks = start_ticks
        self._body = body
        self._exit = exit_process
        self._stopping = threading.Event()

    def run_until_stopped(self, stopping: threading.Event, *, poll_seconds: float) -> None:
        """Run jobs until ``stopping`` is set; a database fault waits one poll and retries."""
        self._stopping = stopping
        while not stopping.is_set():
            try:
                claimed = self.run_once()
            except CONTROL_FAULTS:
                logger.exception("A job pass failed in the database; retrying after the poll")
                claimed = False
            if not claimed:
                stopping.wait(poll_seconds)

    def _deadline_monotonic(self, deadline_at: datetime) -> float:
        with Session(self._engine) as db:
            moment = database_now(db)
        return monotonic() + max((deadline_at - moment).total_seconds(), 0)


class KindLoop(JobLoop):
    """Run the jobs of one registered kind one at a time as calls in this process.

    The body publishes and returns, or raises ``JobRefused`` with its failure code. A
    refusal the watch recorded names the outcome of a body that did not publish.
    """

    def __init__(self, engine: Engine, kind: JobKind, **loop: Any) -> None:
        self._wall = timedelta(seconds=kind.wall_deadline_seconds)
        super().__init__(engine, body=kind.body, **loop)
        self._kind = kind
        self._owner = f"{self._host.service_instance_id}:{os.getpid()}"

    def run_once(self) -> bool:
        """Claim and run one job; return whether any was claimed."""
        claimed = transact(
            self._engine, lambda db: job_queue.claim(db, self._kind, owner=self._owner)
        )
        if claimed is None:
            return False
        self.run_claim(claimed)
        return True

    def run_claim(self, claimed: JobClaim) -> None:
        """Run ``claimed`` under a watch, then release it unless its body published."""
        self.current = claimed.token
        policy = self._kind.policy
        outcome: JobRefused | None = JobRefused("internal_error")
        try:
            deadline = self._deadline_monotonic(claimed.claimed_at + self._wall)
            outcome, refusal = run_watched(
                lambda stop: self._outcome(claimed, stop, deadline),
                deadline=deadline,
                heartbeat=lambda: transact(
                    self._engine, lambda db: job_queue.heartbeat(db, claimed)
                ),
                heartbeat_seconds=policy.heartbeat_seconds or claimed.lease_seconds / 3,
                stopping=self._stopping,
                stopped_code=WORKER_STOPPED,
                stop_backend=partial(self._stop_backend, claimed),
                exit_process=self._exit,
            )
            if outcome is not None and refusal is not None:
                outcome = JobRefused(refusal)
        finally:
            try:
                confirmed = self._stop_backend(claimed, terminate=True)
                if outcome is not None:
                    ended = outcome
                    state = transact(
                        self._engine,
                        lambda db: job_queue.release(
                            db, claimed, ended.code, detail=ended.detail,
                            backend_confirmed=confirmed,
                        ),
                    )
                    logger.info(
                        "Job %s body returned %s; state now %s", claimed.job_id, ended.code, state
                    )
            finally:
                self.current = None

    def _outcome(
        self, claimed: JobClaim, stop: threading.Event, deadline: float
    ) -> JobRefused | None:
        try:
            self._body(claimed, stop=stop, wall_deadline_monotonic=deadline)
        except JobRefused as refused:
            return refused
        return None

    def _stop_backend(self, claimed: JobClaim, *, terminate: bool) -> bool:
        try:
            with Session(self._engine) as db:
                return job_queue.stop_backend(db, claimed, terminate=terminate)
        except DBAPIError:
            logger.exception(
                "Backend stop unconfirmed for job %s; recovery retained", claimed.job_id
            )
            return False


class JobReaper:
    """One pass of the watchdog over previews, then of ``reap`` over jobs."""

    def __init__(self, watchdog: PreviewWatchdog, engine: Engine, loops: list[KindLoop]) -> None:
        self._watchdog = watchdog
        self._engine = engine
        self._loops = loops

    def run_once(self) -> None:
        """Recover what no loop of this process is running."""
        try:
            self._watchdog.run_once()
        finally:
            running = {loop.current for loop in self._loops}
            transact(self._engine, lambda db: job_queue.reap(db, running=running))
