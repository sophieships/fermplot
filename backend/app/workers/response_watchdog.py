"""Independent watchdog that recovers work whose supervisor stopped or refused it.

It acts only on durable scalar attempts, contained previews and artifact materialization
attempts claimed on this host and PID namespace, signals a child only through a pidfd
verified against the recorded start ticks, cancels then terminates the registered
scientific backend by PID, start time and application name, and releases a slot only after
the child's exit is proven. Work claimed on another host is left alone.
"""

from __future__ import annotations

import logging
import signal
import threading
from collections.abc import Callable
from datetime import datetime, timedelta

from sqlalchemy import Engine, and_, or_, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.clock import utc_now
from app.models.domain import (
    ArtifactMaterializationAttempt,
    ResponseJobAttempt,
    ScientificPreviewAttempt,
)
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
TERMINATE_GRACE_SECONDS = 5.0
KILL_WAIT_SECONDS = 10.0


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
        self, engine: Engine, *, host: HostIdentity, now: Callable[[], datetime] = utc_now
    ) -> None:
        self._engine = engine
        self._host = host
        self._now = now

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
                removed = expire_preparations(db, now=self._now())
                db.commit()
            if removed:
                logger.info("Expired %s preparation admissions", removed)
        except DBAPIError:
            logger.exception("Preparation expiry failed; retrying on the next pass")

    def _recover_attempts(self) -> int:
        now = self._now()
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
                        and_(
                            ResponseJobAttempt.sql_deadline_at <= now,
                            ResponseJobAttempt.backend_pid.is_not(None),
                        ),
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

    def _recover_previews(self) -> int:
        """End and release contained previews their own supervisor can no longer finish."""
        now = self._now()
        with Session(self._engine) as db:
            previews = db.execute(
                select(ScientificPreviewAttempt)
                .where(
                    ScientificPreviewAttempt.released_at.is_(None),
                    ScientificPreviewAttempt.claimed_at.is_not(None),
                    ScientificPreviewAttempt.host_boot_id == self._host.boot_id,
                    ScientificPreviewAttempt.pid_namespace_inode
                    == self._host.pid_namespace_inode,
                    or_(
                        ScientificPreviewAttempt.finished_at.is_not(None),
                        ScientificPreviewAttempt.cancel_requested_at.is_not(None),
                        ScientificPreviewAttempt.deadline_at <= now,
                    ),
                )
                .order_by(ScientificPreviewAttempt.created_at)
            ).scalars().all()
            db.expunge_all()
        return sum(1 for preview in previews if self._recover_preview(preview))

    def _recover_artifact_attempts(self) -> int:
        """End and release materialization attempts their own supervisor can no longer finish."""
        now = self._now()
        model = ArtifactMaterializationAttempt
        with Session(self._engine) as db:
            attempts = db.execute(
                select(model)
                .where(
                    model.released_at.is_(None),
                    model.host_boot_id == self._host.boot_id,
                    model.pid_namespace_inode == self._host.pid_namespace_inode,
                    or_(
                        model.finished_at.is_not(None),
                        model.cancel_requested_at.is_not(None),
                        model.lease_expires_at <= now,
                        model.wall_deadline_at <= now,
                        and_(model.sql_deadline_at <= now, model.backend_pid.is_not(None)),
                    ),
                )
                .order_by(model.claimed_at)
            ).scalars().all()
            db.expunge_all()
        return sum(1 for attempt in attempts if self._recover_artifact(attempt))

    def _artifact_reason(
        self, attempt: ArtifactMaterializationAttempt, now: datetime
    ) -> str | None:
        if attempt.finished_at is not None:
            return attempt.terminal_reason
        if attempt.cancel_requested_at is not None:
            return "cancelled"
        if attempt.wall_deadline_at <= now:
            return "deadline_exceeded"
        if attempt.lease_expires_at <= now:
            return "lease_expired"
        return None

    def _recover_artifact(self, attempt: ArtifactMaterializationAttempt) -> bool:
        now = self._now()
        reason = self._artifact_reason(attempt, now)
        if reason is None:
            # Only the preparation deadline selected it: end the registered backend and
            # leave the attempt to its own supervisor.
            return self._stop_artifact_backend(
                attempt,
                terminate=attempt.sql_deadline_at + timedelta(seconds=TERMINATE_GRACE_SECONDS)
                <= now,
            )
        supervisor_gone = not supervisor_alive(
            attempt.supervisor_pid, attempt.supervisor_start_ticks
        )
        exited = True
        if attempt.child_pid is None:
            if not supervisor_gone:
                return False
            if reason == "lease_expired":
                reason = "supervisor_lost"
        else:
            handle = ChildHandle.open(attempt.child_pid, attempt.child_start_ticks)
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
            elif reason == "lease_expired":
                reason = "supervisor_lost"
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
        supervisor_gone = not supervisor_alive(
            preview.supervisor_pid, preview.supervisor_start_ticks
        )
        exited = True
        if preview.child_pid is not None:
            handle = ChildHandle.open(preview.child_pid, preview.child_start_ticks)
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

    def _reason(self, attempt: ResponseJobAttempt, now: datetime) -> str | None:
        if attempt.finished_at is not None:
            return attempt.terminal_reason
        if attempt.cancel_requested_at is not None:
            return "cancelled"
        if attempt.wall_deadline_at <= now:
            return "deadline_exceeded"
        if attempt.lease_expires_at <= now:
            return "lease_expired"
        return None

    def _recover(self, attempt: ResponseJobAttempt) -> bool:
        now = self._now()
        reason = self._reason(attempt, now)
        if reason is None:
            # Only the SQL deadline selected it: end the registered backend, keep the attempt.
            return self._stop_backend(
                attempt,
                terminate=attempt.sql_deadline_at + timedelta(seconds=TERMINATE_GRACE_SECONDS)
                <= now,
            )
        supervisor_gone = not supervisor_alive(
            attempt.supervisor_pid, attempt.supervisor_start_ticks
        )
        exited = True
        if attempt.child_pid is None:
            if not supervisor_gone:
                return False
            if reason == "lease_expired":
                reason = "supervisor_lost"
        else:
            handle = ChildHandle.open(attempt.child_pid, attempt.child_start_ticks)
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
            if supervisor_gone and reason == "lease_expired":
                reason = "supervisor_lost"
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
