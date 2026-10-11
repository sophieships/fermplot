"""Delete dead refresh-token families on a timer inside the worker process."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.services.sessions import purge_dead_sessions

logger = logging.getLogger(__name__)

DEFAULT_SESSION_PURGE_SECONDS = 3600.0


def purge_once(session_factory: Callable[[], Session]) -> int:
    """Run one purge in its own transaction and return how many families it deleted."""
    with session_factory() as db:
        try:
            purged = purge_dead_sessions(db)
            db.commit()
        except SQLAlchemyError:
            db.rollback()
            logger.exception("Session purge failed; retrying on the next interval")
            return 0
    if purged:
        logger.info("Purged %s dead sessions", purged)
    return purged


def run_until_stopped(
    session_factory: Callable[[], Session],
    stopping: threading.Event,
    *,
    interval_seconds: float = DEFAULT_SESSION_PURGE_SECONDS,
) -> None:
    """Purge at start and then every ``interval_seconds`` until ``stopping`` is set."""
    while not stopping.is_set():
        purge_once(session_factory)
        stopping.wait(interval_seconds)
