"""Independent watchdog that recovers attempts whose supervisor stopped or refused them.

It acts only on attempts claimed on this host and PID namespace, signals a child only
through a pidfd verified against the recorded start ticks, cancels then terminates the
registered scientific backend by PID, start time and application name, and releases a
slot only after the child's exit is proven. An attempt from another host is left alone.
"""

from __future__ import annotations

import logging
import signal
import threading
from datetime import datetime, timezone

from sqlalchemy import Engine, or_, select, text
from sqlalchemy.orm import Session

from app.models.domain import ResponseJobAttempt
from app.workers.process_identity import ChildHandle, HostIdentity
from app.workers.response_control import (
    bound_control_session,
    finish_attempt,
    record_job_failure,
    release_attempt,
    supervisor_alive,
)

logger = logging.getLogger(__name__)
WATCHDOG_ACTOR = "response-watchdog"
TERMINATE_GRACE_SECONDS = 5.0
KILL_WAIT_SECONDS = 10.0


class ResponseWatchdog:
    """Terminate and release refused or orphaned attempts with verified process identity."""

    def __init__(self, engine: Engine, *, host: HostIdentity) -> None:
        self._engine = engine
        self._host = host

    def run_once(self) -> int:
        """Recover every local attempt that is refused, expired or finished but unreleased."""
        now = datetime.now(timezone.utc)
        with Session(self._engine) as db:
            attempts = db.execute(
                select(ResponseJobAttempt)
                .where(
                    ResponseJobAttempt.released_at.is_(None),
                    ResponseJobAttempt.host_boot_id == self._host.boot_id,
                    ResponseJobAttempt.pid_namespace_inode == self._host.pid_namespace_inode,
                    or_(
                        ResponseJobAttempt.finished_at.is_not(None),
                        ResponseJobAttempt.cancel_requested_at.is_not(None),
                        ResponseJobAttempt.lease_expires_at <= now,
                        ResponseJobAttempt.wall_deadline_at <= now,
                    ),
                )
                .order_by(ResponseJobAttempt.claimed_at)
            ).scalars().all()
            db.expunge_all()
        recovered = 0
        for attempt in attempts:
            if self._recover(attempt):
                recovered += 1
        return recovered

    def _reason(self, attempt: ResponseJobAttempt, now: datetime) -> str:
        if attempt.finished_at is not None:
            return attempt.terminal_reason
        if attempt.cancel_requested_at is not None:
            return "cancelled"
        if attempt.wall_deadline_at <= now:
            return "deadline_exceeded"
        return "lease_expired"

    def _recover(self, attempt: ResponseJobAttempt) -> bool:
        now = datetime.now(timezone.utc)
        reason = self._reason(attempt, now)
        supervisor_gone = not supervisor_alive(
            attempt.supervisor_pid, attempt.supervisor_start_ticks
        )
        if attempt.child_pid is None:
            if not supervisor_gone:
                return False
            if reason == "lease_expired":
                reason = "supervisor_lost"
        else:
            handle = ChildHandle.open(attempt.child_pid, attempt.child_start_ticks)
            if handle is not None:
                self._stop_backend(attempt, cancel_only=True)
                exited = handle.terminate(
                    grace_seconds=TERMINATE_GRACE_SECONDS, kill_wait_seconds=KILL_WAIT_SECONDS
                )
                handle.close()
                if not exited:
                    logger.error("Child %s survived termination; slot retained", attempt.child_pid)
                    return False
            if supervisor_gone and reason == "lease_expired":
                reason = "supervisor_lost"
            self._stop_backend(attempt, cancel_only=False)
        with Session(self._engine) as db:
            bound_control_session(db)
            if attempt.finished_at is None:
                if not finish_attempt(db, attempt.id, reason=reason, exit_confirmed=True):
                    release_attempt(db, attempt.id)
            else:
                release_attempt(db, attempt.id)
            state = record_job_failure(db, attempt.job_id, code=reason, actor_name=WATCHDOG_ACTOR)
            db.commit()
        logger.warning("Watchdog released attempt %s (%s); job now %s", attempt.id, reason, state)
        return True

    def _stop_backend(self, attempt: ResponseJobAttempt, *, cancel_only: bool) -> None:
        if attempt.backend_pid is None:
            return
        function = "pg_cancel_backend" if cancel_only else "pg_terminate_backend"
        with Session(self._engine) as db:
            db.execute(
                text(
                    f"SELECT {function}(pid) FROM pg_stat_activity"
                    " WHERE pid = :pid AND backend_start = :started"
                    " AND application_name = :name"
                ),
                {
                    "pid": attempt.backend_pid,
                    "started": attempt.backend_start,
                    "name": attempt.backend_application_name,
                },
            )
            db.commit()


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
