"""Run response jobs, response previews and every registered job kind on worker threads.

Each family has one loop thread that claims one job at a time and calls the job body in
this process under ``run_watched``. The exit is confirmed when the body returns; the
backend is confirmed by the backend stop. A reaper thread recovers attempts and jobs that
no loop of this process is running.
"""

from __future__ import annotations

import logging
import os
import threading
from functools import partial
from typing import Any

from sqlalchemy import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.attempt_policies import (
    FAMILY_POLICIES,
    watchdog_interval,
)
from app.core.env import env_float, env_int
from app.db.database import DATABASE_URL
from app.schemas.response_preview import PreviewChildSuccess, PreviewClaim
from app.services.attempt_state import DEADLINE_EXCEEDED, LEASE_EXPIRED
from app.services.retained_storage import MAX_RETAINED_BYTES
from app.services.upload_storage import resolve_upload_storage_dir
# Importing the module registers its job kind.
from app.workers import artifact_control as artifact_control
from app.workers import preview_child, response_child
from app.workers.attempt_updates import bound_control_session
from app.workers.job_consumers import RESPONSE_CONSUMER, Consumer
from app.workers.job_kinds import JobKind, registered_kinds
from app.workers.job_loop import WORKER_STOPPED, JobLoop, JobReaper, KindLoop
from app.workers.job_watch import ExitProcess, run_watched
from app.workers.preview_control import (
    claim_next_preview,
    finalize_preview,
    preview_refused,
    stop_preview_backend,
)
from app.workers.process_identity import local_identity
from app.workers.response_control import PUBLISHED, control_engine
from app.workers.response_watchdog import ResponseWatchdog
from app.workers.response_watchdog import run_until_stopped as reap_until_stopped

logger = logging.getLogger(__name__)
REFUSAL_POLL_SECONDS = 0.2

def _settled(report: dict | None, refusal: str | None) -> tuple[dict | None, str | None]:
    """Keep a publication over a later refusal; send a reported deadline through the lapse read."""
    if report is not None and report.get("outcome") == PUBLISHED:
        return report, None
    if refusal is None and report is not None and report.get("code") == DEADLINE_EXCEEDED:
        return None, DEADLINE_EXCEEDED
    return report, refusal


class AttemptLoop(JobLoop):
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
                stop_backend=partial(self._stop_backend, claimed),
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


class PreviewLoop(JobLoop):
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
                stop_backend=partial(self._stop_backend, claim),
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


def _poll_seconds(kind: JobKind) -> float:
    if kind.poll_setting is None:
        return kind.poll_seconds
    return env_float(kind.poll_setting, default=kind.poll_seconds, minimum=0, blank="default")


def start_job_threads(
    stopping: threading.Event, *, exit_process: ExitProcess = os._exit
) -> tuple[list[threading.Thread], list[Engine]]:
    """Start the response and preview loops, a loop per job kind and the reaper.

    Returns the started threads and the engines to dispose once they have joined.
    """
    host, start_ticks = local_identity()
    storage_root = resolve_upload_storage_dir()
    response = FAMILY_POLICIES["response"]
    kinds = {f"{kind.name.replace('_', '-')}-jobs": kind for kind in registered_kinds()}
    lease_seconds, heartbeat_seconds = response_child.lease_and_heartbeat_seconds()
    max_retained = env_int(
        "RESPONSE_MAX_RETAINED_BYTES", default=MAX_RETAINED_BYTES, minimum=0, blank="default"
    )
    engines = {
        name: control_engine(DATABASE_URL, f"fermplot-{name}")
        for name in ("response-jobs", *kinds, "preview-jobs", "job-reaper")
    }
    identity = {"host": host, "start_ticks": start_ticks, "exit_process": exit_process}
    kind_loops = {name: KindLoop(engines[name], kind, **identity) for name, kind in kinds.items()}
    loops: dict[str, tuple[JobLoop, float]] = {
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
        **{name: (loop, _poll_seconds(kinds[name])) for name, loop in kind_loops.items()},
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
    reaper = JobReaper(
        ResponseWatchdog(
            engines["job-reaper"],
            running=lambda attempt_id: any(
                loop.current == attempt_id for loop, _ in loops.values()
            ),
        ),
        engines["job-reaper"],
        list(kind_loops.values()),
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
