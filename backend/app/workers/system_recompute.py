"""Check for stale retained responses on startup, notification and poll."""

import logging
from threading import Event

from sqlalchemy import Engine
from sqlalchemy.exc import OperationalError

from app.services.command_transactions import CommandBusyError
from app.services.system_recompute import check_recompute

logger = logging.getLogger(__name__)


def run_until_stopped(
    engine: Engine, stopping: Event, *, wake: Event, interval_seconds: float = 30.0
) -> None:
    """Sweep on the catalogue and plan wake, polling to catch job completion and missed wakes."""
    while not stopping.is_set():
        wake.clear()
        try:
            with engine.connect() as connection:
                check_recompute(connection, stopping=stopping.is_set)
        except (CommandBusyError, OperationalError):
            logger.warning("System recompute database check failed", exc_info=True)
        wake.wait(interval_seconds)
