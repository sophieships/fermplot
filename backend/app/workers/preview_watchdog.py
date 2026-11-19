"""Watchdog that recovers response previews whose owner stopped or refused them.

It cancels then terminates the registered scientific backend by PID, start time and
application name, and releases a preview's slot once its owner can no longer run it. It
acts on previews claimed anywhere and leaves alone only those a loop of its own process
is running. It also sweeps long-expired preparation admissions.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from datetime import datetime
from uuid import UUID

from sqlalchemy import Engine, or_, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.clock import database_now
from app.models.domain import ScientificPreviewAttempt
from app.services.attempt_state import awaiting_release, lapse, within_bounds
from app.services.scientific_admission import expire_preparations
from app.workers.attempt_updates import bound_control_session
from app.workers.preview_control import finalize_preview, stop_preview_backend

logger = logging.getLogger(__name__)


class PreviewWatchdog:
    """End the backends of refused or orphaned previews and release them."""

    def __init__(
        self,
        engine: Engine,
        *,
        now: Callable[[], datetime] | None = None,
        running: Callable[[UUID], bool] = lambda _preview_id: False,
    ) -> None:
        self._engine = engine
        self._now = now
        self._running = running

    def _owner_alive(self, preview: ScientificPreviewAttempt, now: datetime) -> bool:
        """Say whether the preview's owner may still be running it.

        A loop of this process owns what it is running, and any other worker is taken to
        be alive until the preview's deadline has passed.
        """
        return self._running(preview.id) or lapse(preview, now) is None

    def _clock(self, db: Session) -> datetime:
        return self._now() if self._now is not None else database_now(db)

    def _moment(self) -> datetime:
        with Session(self._engine) as db:
            return self._clock(db)

    def run_once(self) -> int:
        """Recover local refused, expired or unreleased work and end overdue backends."""
        recovered = self._recover_previews()
        self._expire_preparations()
        return recovered

    def _expire_preparations(self) -> None:
        """Drop long-expired admissions nothing occupies, in their own short transaction.

        Nothing else sweeps them, so without this pass admission rows and the previews no
        loop ever claimed accumulate for the life of the deployment.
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

    def _recoverable(self) -> list[ScientificPreviewAttempt]:
        """Read the unreleased previews that are finished, cancelled or past their deadline."""
        model = ScientificPreviewAttempt
        with Session(self._engine) as db:
            now = self._clock(db)
            previews = list(db.execute(
                select(model)
                .where(
                    awaiting_release(model),
                    or_(
                        model.finished_at.is_not(None),
                        model.cancel_requested_at.is_not(None),
                        ~within_bounds(model, now),
                    ),
                )
                .order_by(model.created_at)
            ).scalars())
            db.expunge_all()
        return previews

    def _recover_previews(self) -> int:
        """End and release previews their owner can no longer finish."""
        previews = self._recoverable()
        return sum(1 for preview in previews if self._recover_preview(preview))

    def _preview_reason(self, preview: ScientificPreviewAttempt) -> str:
        if preview.terminal_reason is not None:
            return preview.terminal_reason
        if preview.cancel_requested_at is not None:
            return "preview_cancelled"
        return "preview_deadline_exceeded"

    def _recover_preview(self, preview: ScientificPreviewAttempt) -> bool:
        if self._owner_alive(preview, self._moment()):
            return False
        backend_confirmed = self._stop_preview(preview, terminate=True)
        with Session(self._engine) as db:
            reason = finalize_preview(
                db,
                preview_id=preview.id,
                token=preview.token,
                code=self._preview_reason(preview),
                payload=None,
                exit_confirmed=True,
                backend_confirmed=backend_confirmed,
            )
            db.commit()
        if reason is None:
            logger.info("Preview %s was finalised by its owner before the watchdog", preview.id)
            return False
        if not backend_confirmed:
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


def run_until_stopped(watchdog: PreviewWatchdog, stopping: threading.Event, interval: float):
    """Poll the watchdog until ``stopping`` is set."""
    while not stopping.is_set():
        try:
            watchdog.run_once()
        except Exception:
            logger.exception("Watchdog pass failed; retrying after the interval")
        stopping.wait(interval)

