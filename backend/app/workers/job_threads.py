"""Run response jobs, response previews and artifact materializations on worker threads.

Each family has one loop thread that claims one job at a time with the existing claim
function and calls the job body in this process. A watch thread beside the body renews
the lease, sets the body's ``stop`` when the database refuses the attempt or the worker
is stopping, and ends the process with exit code 70 when the body outlives its wall
deadline by the grace period. The exit is confirmed when the body returns; the backend
is confirmed by the existing backend stop. A reaper thread recovers attempts that no
loop of this process is running.
"""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable
from datetime import datetime
from functools import partial
from time import monotonic
from typing import Any
from uuid import UUID

from sqlalchemy import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.attempt_policies import (
    FAMILY_POLICIES,
    TERMINATE_GRACE_SECONDS,
    watchdog_interval,
)
from app.core.clock import database_now
from app.core.env import env_float, env_int
from app.db.database import DATABASE_URL
from app.schemas.response_preview import PreviewChildSuccess, PreviewClaim
from app.services.attempt_state import DEADLINE_EXCEEDED, LEASE_EXPIRED
from app.services.retained_storage import MAX_RETAINED_BYTES
from app.services.upload_storage import resolve_upload_storage_dir
from app.workers import artifact_child, preview_child, response_child
from app.workers.attempt_updates import bound_control_session
from app.workers.job_consumers import ARTIFACT_CONSUMER, RESPONSE_CONSUMER, Consumer
from app.workers.preview_control import (
    claim_next_preview,
    finalize_preview,
    preview_refused,
    stop_preview_backend,
)
from app.workers.process_identity import HostIdentity, local_identity
from app.workers.response_control import PUBLISHED, control_engine
from app.workers.response_watchdog import ResponseWatchdog
from app.workers.response_watchdog import run_until_stopped as reap_until_stopped
from app.workers.thread_death import WORKER_FATAL_EXIT_CODE

logger = logging.getLogger(__name__)
WATCH_POLL_SECONDS = 0.2
REFUSAL_POLL_SECONDS = 0.2
WORKER_STOPPED = "worker_stopped"

type ExitProcess = Callable[[int], object]


class _Watch:
    """Renew one running job and refuse it on the database's word or a stop."""

    def __init__(
        self,
        *,
        heartbeat: Callable[[], str | None],
        heartbeat_seconds: float,
        stopping: threading.Event,
        stopped_code: str | None,
    ) -> None:
        self._heartbeat = heartbeat
        self._heartbeat_seconds = heartbeat_seconds
        self._stopping = stopping
        self._stopped_code = stopped_code
        self.stop = threading.Event()
        self.done = threading.Event()
        self.refusal: str | None = None

    def run(self) -> None:
        next_beat = monotonic()
        renewing = True
        while not self.done.wait(WATCH_POLL_SECONDS):
            if self.refusal is not None:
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
        except DBAPIError:
            logger.warning("Missed a heartbeat; the lease bounds the attempt", exc_info=True)
            return None

    def _refuse(self, reason: str) -> None:
        self.refusal = reason
        self.stop.set()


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
    exit_process: ExitProcess = os._exit,
) -> tuple[Any, str | None]:
    """Call ``body(stop)`` on this thread with a watch beside it.

    Returns the body's result and the refusal the watch recorded, if any. The watch sets
    ``stop`` on a refusal, or with ``stopped_code`` once ``stopping`` is set. A timer calls
    ``exit_process(70)`` once ``deadline`` plus the grace period has passed.
    """
    watch = _Watch(
        heartbeat=heartbeat,
        heartbeat_seconds=heartbeat_seconds,
        stopping=stopping,
        stopped_code=stopped_code,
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


def _settled(report: dict | None, refusal: str | None) -> tuple[dict | None, str | None]:
    """Keep a publication over a later refusal; send a reported deadline through the lapse read."""
    if report is not None and report.get("outcome") == PUBLISHED:
        return report, None
    if refusal is None and report is not None and report.get("code") == DEADLINE_EXCEEDED:
        return None, DEADLINE_EXCEEDED
    return report, refusal


class _JobLoop:
    """The loop, deadline and running attempt the three in-process families share."""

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
            except DBAPIError:
                logger.exception("A job pass failed in the database; retrying after the poll")
                claimed = False
            if not claimed:
                stopping.wait(poll_seconds)

    def _deadline_monotonic(self, deadline_at: datetime) -> float:
        with Session(self._engine) as db:
            moment = database_now(db)
        return monotonic() + max((deadline_at - moment).total_seconds(), 0)


class AttemptLoop(_JobLoop):
    """Run response or artifact attempts one at a time as calls in this process.

    ``body`` is the family's job body without its per-attempt arguments: it receives the
    claim and keyword arguments ``stop`` and ``wall_deadline_monotonic``.
    """

    def __init__(
        self,
        engine: Engine,
        *,
        consumer: Consumer,
        lease_seconds: int = FAMILY_POLICIES["response"].lease_seconds,
        heartbeat_seconds: float = FAMILY_POLICIES["response"].heartbeat_seconds,
        sql_deadline_seconds: int = FAMILY_POLICIES["response"].sql_deadline_seconds,
        wall_deadline_seconds: int = FAMILY_POLICIES["response"].wall_deadline_seconds,
        **loop: Any,
    ) -> None:
        super().__init__(engine, **loop)
        self._consumer = consumer
        self._lease_seconds = lease_seconds
        self._heartbeat_seconds = heartbeat_seconds
        self._sql_deadline_seconds = sql_deadline_seconds
        self._wall_deadline_seconds = wall_deadline_seconds

    def run_once(self) -> bool:
        """Claim and run one attempt; return whether any job was claimed."""
        with Session(self._engine) as db:
            claimed = self._consumer.claim_next(
                db,
                host=self._host,
                supervisor_pid=os.getpid(),
                supervisor_start_ticks=self._start_ticks,
                lease_seconds=self._lease_seconds,
                sql_deadline_seconds=self._sql_deadline_seconds,
                wall_deadline_seconds=self._wall_deadline_seconds,
            )
        if claimed is None:
            return False
        self.run_attempt(claimed)
        return True

    def run_attempt(self, claimed: Any) -> None:
        """Run ``claimed`` under a watch and finalise it with its exit confirmed."""
        self.current = claimed.attempt_id
        report = refusal = None
        try:
            deadline = self._deadline_monotonic(claimed.wall_deadline_at)
            report, refusal = run_watched(
                lambda stop: self._body(claimed, stop=stop, wall_deadline_monotonic=deadline),
                deadline=deadline,
                heartbeat=partial(
                    self._consumer.heartbeat, self._engine, claimed, self._lease_seconds
                ),
                heartbeat_seconds=self._heartbeat_seconds,
                stopping=self._stopping,
                stopped_code=WORKER_STOPPED,
                exit_process=self._exit,
            )
            if report is not None and not self._consumer.report_valid(report):
                report = None
        finally:
            try:
                backend_confirmed = self._stop_backend(claimed, terminate=True)
                self._finalise(claimed, *_settled(report, refusal), True, backend_confirmed)
            finally:
                self.current = None

    def _at_deadline(self, claimed: Any) -> str:
        """Name a lapse the local deadline caught; the database says if the lease ran out first."""
        try:
            lapsed = self._consumer.lapse(self._engine, claimed)
        except DBAPIError:
            logger.exception(
                "Lapse unread for attempt %s; recorded at its deadline", claimed.attempt_id
            )
            return DEADLINE_EXCEEDED
        return LEASE_EXPIRED if lapsed == LEASE_EXPIRED else DEADLINE_EXCEEDED

    def _stop_backend(self, claimed: Any, *, terminate: bool) -> bool:
        try:
            return self._consumer.stop_backend(self._engine, claimed, terminate)
        except DBAPIError:
            logger.exception(
                "Backend stop unconfirmed for attempt %s; recovery retained", claimed.attempt_id
            )
            return False

    def _finalise(
        self,
        claimed: Any,
        report: dict | None,
        refusal: str | None,
        exited: bool,
        backend_confirmed: bool,
    ) -> None:
        detail = None
        if refusal == DEADLINE_EXCEEDED:
            code = self._at_deadline(claimed)
        elif refusal is not None:
            code = refusal
        elif report is None:
            code = "internal_error"
        elif report.get("outcome") == PUBLISHED:
            code = PUBLISHED
        else:
            code, detail = report["code"], report.get("detail")
        with Session(self._engine) as db:
            state = self._consumer.finalize(
                db,
                claimed,
                attempt_id=claimed.attempt_id,
                token=claimed.token,
                code=code,
                detail=detail,
                exit_confirmed=exited,
                backend_confirmed=backend_confirmed,
            )
            db.commit()
        if state is None:
            logger.warning("Attempt %s was already finalised by another owner", claimed.attempt_id)
        else:
            logger.info("Attempt %s ended with %s; state now %s", claimed.attempt_id, code, state)


class PreviewLoop(_JobLoop):
    """Run response previews one at a time as calls in this process.

    ``body`` receives the claim and keyword arguments ``stop`` and ``deadline_monotonic``.
    A stopping worker lets a preview finish inside its ten seconds.
    """

    def run_once(self) -> bool:
        """Claim and run one preview; return whether any was claimed."""
        with Session(self._engine) as db:
            claim = claim_next_preview(
                db,
                host=self._host,
                supervisor_pid=os.getpid(),
                supervisor_start_ticks=self._start_ticks,
            )
        if claim is None:
            return False
        self.run_preview(claim)
        return True

    def run_preview(self, claim: PreviewClaim) -> None:
        """Evaluate ``claim`` under a watch and finalise it with its exit confirmed."""
        self.current = claim.preview_id
        report = refusal = None
        try:
            deadline = self._deadline_monotonic(claim.deadline_at)
            outcome, refusal = run_watched(
                lambda stop: self._body(claim, stop=stop, deadline_monotonic=deadline),
                deadline=deadline,
                heartbeat=partial(self._refused, claim),
                heartbeat_seconds=REFUSAL_POLL_SECONDS,
                stopping=self._stopping,
                stopped_code=None,
                exit_process=self._exit,
            )
            if isinstance(outcome, PreviewChildSuccess):
                report = outcome
            elif refusal is None:
                refusal = outcome.code
        finally:
            try:
                backend_confirmed = self._stop_backend(claim, terminate=True)
                self._finalise(claim, report, refusal, True, backend_confirmed)
            finally:
                self.current = None

    def _refused(self, claim: PreviewClaim) -> str | None:
        with Session(self._engine) as db:
            bound_control_session(db)
            return preview_refused(db, claim)

    def _stop_backend(self, claim: PreviewClaim, *, terminate: bool) -> bool:
        try:
            with Session(self._engine) as db:
                bound_control_session(db)
                confirmed = stop_preview_backend(
                    db, claim.preview_id, claim.token, terminate=terminate
                )
                db.commit()
            return confirmed
        except DBAPIError:
            logger.exception(
                "Backend stop unconfirmed for preview %s; occupancy retained", claim.preview_id
            )
            return False

    def _finalise(
        self,
        claim: PreviewClaim,
        report: PreviewChildSuccess | None,
        refusal: str | None,
        exited: bool,
        backend_confirmed: bool,
    ) -> None:
        code = refusal if refusal is not None else "preview_internal_error"
        payload = None
        if report is not None:
            code, payload = "prepared", report.preview
        with Session(self._engine) as db:
            reason = finalize_preview(
                db,
                preview_id=claim.preview_id,
                token=claim.token,
                code=code,
                payload=payload,
                exit_confirmed=exited,
                backend_confirmed=backend_confirmed,
            )
            db.commit()
        if reason is None:
            logger.warning("Preview %s was already finalised by another owner", claim.preview_id)
        elif not exited or not backend_confirmed:
            logger.warning("Preview %s stays held pending containment proof", claim.preview_id)


def start_job_threads(
    stopping: threading.Event, *, exit_process: ExitProcess = os._exit
) -> tuple[list[threading.Thread], list[Engine]]:
    """Start the response, artifact and preview loops and the reaper until ``stopping``.

    Returns the started threads and the engines to dispose once they have joined.
    """
    host, start_ticks = local_identity()
    storage_root = resolve_upload_storage_dir()
    response, artifact = FAMILY_POLICIES["response"], FAMILY_POLICIES["artifact"]
    lease_seconds, heartbeat_seconds = response_child.lease_and_heartbeat_seconds()
    max_retained = env_int(
        "RESPONSE_MAX_RETAINED_BYTES", default=MAX_RETAINED_BYTES, minimum=0, blank="default"
    )
    engines = {
        name: control_engine(DATABASE_URL, f"fermplot-{name}")
        for name in ("response-jobs", "artifact-jobs", "preview-jobs", "job-reaper")
    }
    identity = {"host": host, "start_ticks": start_ticks, "exit_process": exit_process}
    loops: dict[str, tuple[_JobLoop, float]] = {
        "response-jobs": (
            AttemptLoop(
                engines["response-jobs"],
                consumer=RESPONSE_CONSUMER,
                body=partial(
                    response_child.run_attempt,
                    database_url=DATABASE_URL,
                    storage_root=storage_root,
                    max_retained_bytes=max_retained,
                ),
                lease_seconds=lease_seconds,
                heartbeat_seconds=heartbeat_seconds,
                sql_deadline_seconds=env_int(
                    "RESPONSE_SQL_DEADLINE_SECONDS", default=response.sql_deadline_seconds,
                    minimum=0, blank="default",
                ),
                wall_deadline_seconds=env_int(
                    "RESPONSE_WALL_DEADLINE_SECONDS", default=response.wall_deadline_seconds,
                    minimum=0, blank="default",
                ),
                **identity,
            ),
            env_float(
                "RESPONSE_SUPERVISOR_POLL_SECONDS", default=5.0, minimum=0, blank="default"
            ),
        ),
        "artifact-jobs": (
            AttemptLoop(
                engines["artifact-jobs"],
                consumer=ARTIFACT_CONSUMER,
                body=partial(artifact_child.run_attempt, database_url=DATABASE_URL),
                lease_seconds=artifact.lease_seconds,
                heartbeat_seconds=artifact.heartbeat_seconds,
                sql_deadline_seconds=artifact.sql_deadline_seconds,
                wall_deadline_seconds=artifact.wall_deadline_seconds,
                **identity,
            ),
            env_float(
                "ARTIFACT_SUPERVISOR_POLL_SECONDS", default=2.0, minimum=0, blank="default"
            ),
        ),
        "preview-jobs": (
            PreviewLoop(
                engines["preview-jobs"],
                body=partial(
                    preview_child.run_preview,
                    database_url=DATABASE_URL,
                    storage_root=storage_root,
                ),
                **identity,
            ),
            env_float("RESPONSE_PREVIEW_POLL_SECONDS", default=0.2, minimum=0, blank="default"),
        ),
    }
    reaper = ResponseWatchdog(
        engines["job-reaper"],
        host=None,
        running=lambda attempt_id: any(loop.current == attempt_id for loop, _ in loops.values()),
    )
    threads = [
        threading.Thread(
            target=loop.run_until_stopped,
            args=(stopping,),
            kwargs={"poll_seconds": poll_seconds},
            name=name,
        )
        for name, (loop, poll_seconds) in loops.items()
    ]
    threads.append(
        threading.Thread(
            target=reap_until_stopped,
            args=(reaper, stopping, watchdog_interval()),
            name="job-reaper",
        )
    )
    for thread in threads:
        thread.start()
    return threads, list(engines.values())
