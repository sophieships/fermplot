"""Watchdog that recovers work whose owner stopped or refused it.

It acts on durable scalar attempts, previews and artifact materialization attempts,
cancels then terminates the registered scientific backend by PID, start time and
application name, and releases a slot once the owner can no longer run the work.

Given a host, it is the contained runtime's watchdog: it acts only on attempts claimed on
that host and PID namespace, signals a child only through a pidfd verified against the
recorded start ticks, and releases a slot only after the child's exit is proven. Without
a host it is the worker's reaper: it acts on attempts claimed anywhere and leaves alone
only those a job loop of its own process is running.
"""

from __future__ import annotations

import logging
import signal
import threading
from collections.abc import Callable
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import Engine, and_, or_, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.attempt_policies import KILL_WAIT_SECONDS, TERMINATE_GRACE_SECONDS
from app.core.response_job_status import ResponseFailureCode
from app.models.domain import (
    ArtifactMaterializationAttempt,
    ResponseJobAttempt,
    ScientificPreviewAttempt,
)
from app.core.clock import database_now
from app.services.attempt_state import awaiting_release, lapse, within_bounds
from app.services.scientific_admission import expire_preparations
from app.workers.attempt_updates import bound_control_session
from app.workers.artifact_control import (
    finalize_attempt as finalize_artifact_attempt,
    stop_artifact_backend,
)
from app.workers.preview_control import finalize_preview, stop_preview_backend
from app.workers.process_identity import ChildHandle, HostIdentity
from app.workers.response_control import (
    finalize_attempt,
    stop_registered_backend,
    supervisor_alive,
)

logger = logging.getLogger(__name__)
WATCHDOG_ACTOR = "response-watchdog"


def _owner_drives(handle: ChildHandle, supervisor_gone: bool) -> bool:
    """Close ``handle`` and return True when the claiming supervisor is still alive.

    That supervisor terminates and finalises its own child, and two owners must not race it.
    """
    if supervisor_gone:
        return False
    handle.close()
    return True


class ResponseWatchdog:
    """Terminate and release refused or orphaned attempts with verified process identity."""

    def __init__(
        self,
        engine: Engine,
        *,
        host: HostIdentity | None,
        now: Callable[[], datetime] | None = None,
        running: Callable[[UUID], bool] = lambda _attempt_id: False,
    ) -> None:
        self._engine = engine
        self._host = host
        self._now = now
        self._running = running

    def _owner_alive(self, attempt, now: datetime) -> bool:
        """Say whether the attempt's owner may still be running it.

        Without a host there is no process to probe: a loop of this process owns what it
        is running, and any other worker is taken to be alive until the attempt's lease
        or deadline has lapsed.
        """
        if self._host is None:
            return self._running(attempt.id) or lapse(attempt, now) is None
        return supervisor_alive(attempt.supervisor_pid, attempt.supervisor_start_ticks)

    def _child_pid(self, attempt) -> int | None:
        """Return the recorded child to probe; a PID from another namespace names nothing here."""
        return attempt.child_pid if self._host is not None else None

    def _lost(self, reason: str) -> str:
        """Call a lapsed lease ``supervisor_lost`` where host evidence proved the owner gone."""
        if self._host is not None and reason == ResponseFailureCode.LEASE_EXPIRED:
            return ResponseFailureCode.SUPERVISOR_LOST
        return reason

    def _clock(self, db: Session) -> datetime:
        return self._now() if self._now is not None else database_now(db)

    def _moment(self) -> datetime:
        with Session(self._engine) as db:
            return self._clock(db)

    def run_once(self) -> int:
        """Recover local refused, expired or unreleased work and end overdue backends."""
        recovered = (
            self._recover_attempts()
            + self._recover_previews()
            + self._recover_artifact_attempts()
        )
        self._expire_preparations()
        return recovered

    def _expire_preparations(self) -> None:
        """Drop long-expired admissions nothing occupies, in their own short transaction.

        Nothing else sweeps them, so without this pass admission rows and the previews no
        consumer ever claimed accumulate for the life of the deployment.
        """
        try:
            with Session(self._engine) as db:
                bound_control_session(db)
                removed = expire_preparations(db)
                db.commit()
            if removed:
                logger.info("Expired %s preparation admissions", removed)
        except DBAPIError:
            logger.exception("Preparation expiry failed; retrying on the next pass")

    def _recoverable(self, model, order_by) -> list:
        """Read the unreleased attempts of ``model`` in scope that are refused, lapsed or done."""
        with Session(self._engine) as db:
            now = self._clock(db)
            selected = [
                model.finished_at.is_not(None),
                model.cancel_requested_at.is_not(None),
                ~within_bounds(model, now),
            ]
            if model is not ScientificPreviewAttempt:
                selected.append(and_(model.sql_deadline_at <= now, model.backend_pid.is_not(None)))
            local = (
                ()
                if self._host is None
                else (
                    model.host_boot_id == self._host.boot_id,
                    model.pid_namespace_inode == self._host.pid_namespace_inode,
                )
            )
            attempts = db.execute(
                select(model)
                .where(awaiting_release(model), *local, or_(*selected))
                .order_by(order_by)
            ).scalars().all()
            db.expunge_all()
        return attempts

    def _recover_attempts(self) -> int:
        attempts = self._recoverable(ResponseJobAttempt, ResponseJobAttempt.claimed_at)
        recovered = 0
        for attempt in attempts:
            if self._recover(attempt):
                recovered += 1
        return recovered

    def _recover_previews(self) -> int:
        """End and release contained previews their own supervisor can no longer finish."""
        previews = self._recoverable(ScientificPreviewAttempt, ScientificPreviewAttempt.created_at)
        return sum(1 for preview in previews if self._recover_preview(preview))

    def _recover_artifact_attempts(self) -> int:
        """End and release materialization attempts their own supervisor can no longer finish."""
        attempts = self._recoverable(
            ArtifactMaterializationAttempt, ArtifactMaterializationAttempt.claimed_at
        )
        return sum(1 for attempt in attempts if self._recover_artifact(attempt))

    def _recover_artifact(self, attempt: ArtifactMaterializationAttempt) -> bool:
        now = self._moment()
        reason = self._reason(attempt, now)
        if reason is None:
            # Only the preparation deadline selected it: end the registered backend and
            # leave the attempt to its own supervisor.
            return self._stop_artifact_backend(
                attempt,
                terminate=attempt.sql_deadline_at + timedelta(seconds=TERMINATE_GRACE_SECONDS)
                <= now,
            )
        supervisor_gone = not self._owner_alive(attempt, now)
        exited = True
        child_pid = self._child_pid(attempt)
        if child_pid is None:
            if not supervisor_gone:
                return False
            reason = self._lost(reason)
        else:
            handle = ChildHandle.open(child_pid, attempt.child_start_ticks)
            if handle is not None:
                if _owner_drives(handle, supervisor_gone):
                    return False
                self._stop_artifact_backend(attempt, terminate=False)
                exited = handle.terminate(
                    grace_seconds=TERMINATE_GRACE_SECONDS, kill_wait_seconds=KILL_WAIT_SECONDS
                )
                handle.close()
                if not exited:
                    logger.error(
                        "Materialization child %s survived termination; slot retained",
                        attempt.child_pid,
                    )
            else:
                reason = self._lost(reason)
        backend_confirmed = self._stop_artifact_backend(attempt, terminate=True)
        with Session(self._engine) as db:
            state = finalize_artifact_attempt(
                db,
                request_id=attempt.request_id,
                attempt_id=attempt.id,
                token=attempt.token,
                code=reason,
                exit_confirmed=exited,
                backend_confirmed=backend_confirmed,
                actor_name=WATCHDOG_ACTOR,
            )
            db.commit()
        if state is None:
            logger.info(
                "Materialization attempt %s was finalised by its owner before the watchdog",
                attempt.id,
            )
            return False
        if not exited or not backend_confirmed:
            logger.warning(
                "Materialization attempt %s remains occupied pending containment proof",
                attempt.id,
            )
            return False
        logger.warning(
            "Watchdog released materialization attempt %s (%s); request now %s",
            attempt.id,
            reason,
            state,
        )
        return True

    def _stop_artifact_backend(
        self, attempt: ArtifactMaterializationAttempt, *, terminate: bool
    ) -> bool:
        try:
            with Session(self._engine) as db:
                bound_control_session(db)
                confirmed = stop_artifact_backend(
                    db, attempt.id, attempt.token, terminate=terminate
                )
                db.commit()
            return confirmed
        except DBAPIError:
            logger.exception(
                "Backend stop unconfirmed for materialization attempt %s; recovery retained",
                attempt.id,
            )
            return False

    def _preview_reason(self, preview: ScientificPreviewAttempt) -> str:
        if preview.finished_at is not None:
            return preview.terminal_reason
        if preview.cancel_requested_at is not None:
            return "preview_cancelled"
        return "preview_deadline_exceeded"

    def _recover_preview(self, preview: ScientificPreviewAttempt) -> bool:
        supervisor_gone = not self._owner_alive(preview, self._moment())
        exited = True
        child_pid = self._child_pid(preview)
        if child_pid is not None:
            handle = ChildHandle.open(child_pid, preview.child_start_ticks)
            if handle is not None:
                if _owner_drives(handle, supervisor_gone):
                    return False
                self._stop_preview(preview, terminate=False)
                exited = handle.terminate(
                    grace_seconds=TERMINATE_GRACE_SECONDS, kill_wait_seconds=KILL_WAIT_SECONDS
                )
                handle.close()
                if not exited:
                    logger.error(
                        "Preview child %s survived termination; slot retained", preview.child_pid
                    )
        elif not supervisor_gone:
            return False
        backend_confirmed = self._stop_preview(preview, terminate=True)
        with Session(self._engine) as db:
            reason = finalize_preview(
                db,
                preview_id=preview.id,
                token=preview.token,
                code=self._preview_reason(preview),
                payload=None,
                exit_confirmed=exited,
                backend_confirmed=backend_confirmed,
            )
            db.commit()
        if reason is None:
            logger.info("Preview %s was finalised by its owner before the watchdog", preview.id)
            return False
        if not exited or not backend_confirmed:
            logger.warning("Preview %s remains occupied pending containment proof", preview.id)
            return False
        logger.warning("Watchdog released preview %s (%s)", preview.id, reason)
        return True

    def _stop_preview(self, preview: ScientificPreviewAttempt, *, terminate: bool) -> bool:
        try:
            with Session(self._engine) as db:
                bound_control_session(db)
                confirmed = stop_preview_backend(
                    db, preview.id, preview.token, terminate=terminate
                )
                db.commit()
            return confirmed
        except DBAPIError:
            logger.exception(
                "Backend stop unconfirmed for preview %s; recovery retained", preview.id
            )
            return False

    def _reason(
        self, attempt: ResponseJobAttempt | ArtifactMaterializationAttempt, now: datetime
    ) -> str | None:
        if attempt.finished_at is not None:
            return attempt.terminal_reason
        if attempt.cancel_requested_at is not None:
            return "cancelled"
        return lapse(attempt, now)

    def _recover(self, attempt: ResponseJobAttempt) -> bool:
        now = self._moment()
        reason = self._reason(attempt, now)
        if reason is None:
            # Only the SQL deadline selected it: end the registered backend, keep the attempt.
            return self._stop_backend(
                attempt,
                terminate=attempt.sql_deadline_at + timedelta(seconds=TERMINATE_GRACE_SECONDS)
                <= now,
            )
        supervisor_gone = not self._owner_alive(attempt, now)
        exited = True
        child_pid = self._child_pid(attempt)
        if child_pid is None:
            if not supervisor_gone:
                return False
            reason = self._lost(reason)
        else:
            handle = ChildHandle.open(child_pid, attempt.child_start_ticks)
            if handle is not None:
                if _owner_drives(handle, supervisor_gone):
                    return False
                self._stop_backend(attempt, terminate=False)
                exited = handle.terminate(
                    grace_seconds=TERMINATE_GRACE_SECONDS, kill_wait_seconds=KILL_WAIT_SECONDS
                )
                handle.close()
                if not exited:
                    logger.error("Child %s survived termination; slot retained", attempt.child_pid)
            if supervisor_gone:
                reason = self._lost(reason)
        backend_confirmed = self._stop_backend(attempt, terminate=True)
        with Session(self._engine) as db:
            state = finalize_attempt(
                db,
                job_id=attempt.job_id,
                attempt_id=attempt.id,
                token=attempt.token,
                code=reason,
                exit_confirmed=exited,
                backend_confirmed=backend_confirmed,
                actor_name=WATCHDOG_ACTOR,
            )
            db.commit()
        if state is None:
            logger.info("Attempt %s was finalised by its owner before the watchdog", attempt.id)
            return False
        if not exited or not backend_confirmed:
            logger.warning("Attempt %s remains occupied pending containment proof", attempt.id)
            return False
        logger.warning("Watchdog released attempt %s (%s); job now %s", attempt.id, reason, state)
        return True

    def _stop_backend(self, attempt: ResponseJobAttempt, *, terminate: bool) -> bool:
        try:
            with Session(self._engine) as db:
                bound_control_session(db)
                current = db.execute(
                    select(ResponseJobAttempt).where(
                        ResponseJobAttempt.id == attempt.id,
                        ResponseJobAttempt.token == attempt.token,
                    )
                ).scalar_one()
                confirmed = stop_registered_backend(db, current, terminate=terminate)
                db.commit()
            return confirmed
        except DBAPIError:
            logger.exception(
                "Backend stop unconfirmed for attempt %s; recovery retained", attempt.id
            )
            return False


def run_until_stopped(watchdog: ResponseWatchdog, stopping: threading.Event, interval: float):
    """Poll the watchdog until ``stopping`` is set."""
    while not stopping.is_set():
        try:
            watchdog.run_once()
        except Exception:
            logger.exception("Watchdog pass failed; retrying after the interval")
        stopping.wait(interval)


def main() -> int:
    """Run the watchdog loop until SIGTERM or SIGINT."""
    from app.workers.response_runtime import build_watchdog, install_stop_signals

    stopping = threading.Event()
    install_stop_signals(stopping)
    watchdog, interval, engine = build_watchdog()
    try:
        run_until_stopped(watchdog, stopping, interval)
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    raise SystemExit(main())
