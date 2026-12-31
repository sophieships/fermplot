"""The loop each registered job kind runs on its worker thread, and the reaper beside them.

A kind's loop claims one job at a time and calls its body in this process under
``run_watched``. The reaper recovers jobs that no loop of this process is running and
sweeps expired preparation admissions and ended preview jobs.
"""

from __future__ import annotations

import logging
import os
import threading
from contextlib import nullcontext
from datetime import datetime, timedelta
from functools import partial
from time import monotonic
from uuid import UUID, uuid4

from sqlalchemy import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.clock import database_now
from app.core.request_logging import RequestLogContext, request_id_context
from app.services.scientific_admission import expire_preparations
from app.workers import job_backends, job_queue
from app.workers.job_backends import WORKER_STOPPED
from app.workers.job_kinds import JobKind
from app.workers.job_queue import CONTROL_FAULTS, JobClaim, JobRefused, transact
from app.workers.job_watch import ExitProcess, run_watched

logger = logging.getLogger(__name__)
_SERVICE_INSTANCE = uuid4()


class KindLoop:
    """Run the jobs of one registered kind one at a time as calls in this process.

    The body publishes and returns, or raises ``JobRefused`` with its failure code. A
    refusal the watch recorded names the outcome of a body that did not publish.
    """

    current: UUID | None = None

    def __init__(
        self,
        engine: Engine,
        kind: JobKind,
        *,
        exit_process: ExitProcess = os._exit,
    ) -> None:
        self._engine = engine
        self._kind = kind
        self._body = kind.body
        wall = kind.policy.wall_deadline_seconds
        self._wall = timedelta(seconds=wall) if wall is not None else None
        self._owner = f"{_SERVICE_INSTANCE}:{os.getpid()}"
        self._exit = exit_process
        self._stopping = threading.Event()

    def run_until_stopped(
        self,
        stopping: threading.Event,
        *,
        poll_seconds: float,
        wake: threading.Event | None = None,
        slot: threading.Lock | None = None,
    ) -> None:
        """Run jobs until ``stopping`` is set; a database fault waits one poll and retries.

        An idle loop waits at most ``poll_seconds``, less when ``wake`` is set. Whoever
        sets ``wake`` sets it on stop as well.
        """
        self._stopping = stopping
        idle = stopping if wake is None else wake
        while not stopping.is_set():
            try:
                with slot or nullcontext():
                    claimed = not stopping.is_set() and self.run_once()
            except CONTROL_FAULTS:
                logger.exception("A job pass failed in the database; retrying after the poll")
                claimed = False
            if not claimed:
                idle.wait(poll_seconds)
                if wake is not None:
                    wake.clear()

    def _deadline_monotonic(self, deadline_at: datetime) -> float:
        with Session(self._engine) as db:
            moment = database_now(db)
        return monotonic() + max((deadline_at - moment).total_seconds(), 0)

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
        context = RequestLogContext(claimed.request_id) if claimed.request_id else None
        request_token = request_id_context.set(context)
        try:
            deadline = (
                self._deadline_monotonic(claimed.claimed_at + self._wall)
                if self._wall is not None
                else None
            )
            outcome, refusal = run_watched(
                lambda stop: self._outcome(claimed, stop, deadline),
                deadline=deadline,
                # A kind whose failed heartbeat ends the worker skips a held row: its own
                # publication holds the row from `finish` to its commit.
                heartbeat=lambda: transact(
                    self._engine,
                    lambda db: job_queue.heartbeat(
                        db, claimed, skip_locked=self._kind.heartbeat_failure_exits
                    ),
                ),
                heartbeat_seconds=policy.heartbeat_seconds or claimed.lease_seconds / 3,
                stopping=self._stopping,
                stopped_code=None if self._kind.finishes_on_stop else WORKER_STOPPED,
                stop_backend=partial(self._stop_backend, claimed),
                exit_process=self._exit,
                heartbeat_failure_exits=self._kind.heartbeat_failure_exits,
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
                            db,
                            claimed,
                            ended.code,
                            detail=ended.detail,
                            backend_confirmed=confirmed,
                        ),
                    )
                    logger.info(
                        "Job %s body returned %s; state now %s", claimed.job_id, ended.code, state
                    )
            finally:
                self.current = None
                request_id_context.reset(request_token)

    def _outcome(
        self, claimed: JobClaim, stop: threading.Event, deadline: float | None
    ) -> JobRefused | None:
        try:
            self._body(claimed, stop=stop, wall_deadline_monotonic=deadline)
        except JobRefused as refused:
            return refused
        return None

    def _stop_backend(self, claimed: JobClaim, *, terminate: bool) -> bool:
        try:
            with Session(self._engine) as db:
                return job_backends.stop_backend(db, claimed, terminate=terminate)
        except DBAPIError:
            logger.exception(
                "Backend stop unconfirmed for job %s; recovery retained", claimed.job_id
            )
            return False


class JobReaper:
    """One pass of the admission and preview sweep, then of ``reap`` over jobs."""

    def __init__(self, engine: Engine, loops: list[KindLoop]) -> None:
        self._engine = engine
        self._loops = loops

    def run_once(self) -> None:
        """Sweep what has expired and recover what no loop of this process is running."""
        try:
            removed = transact(self._engine, expire_preparations)
            if removed:
                logger.info("Expired %s preparation admissions", removed)
        finally:
            running = {loop.current for loop in self._loops}
            transact(self._engine, lambda db: job_queue.reap(db, running=running))

    def run_until_stopped(self, stopping: threading.Event, interval: float) -> None:
        """Run a pass every ``interval`` seconds until ``stopping`` is set."""
        while not stopping.is_set():
            try:
                self.run_once()
            except Exception:
                logger.exception("Reaper pass failed; retrying after the interval")
            stopping.wait(interval)
