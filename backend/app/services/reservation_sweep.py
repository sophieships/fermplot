"""Settle stale storage reservations on a timer inside their owner, the ingestion worker."""

from __future__ import annotations

import logging
import threading
from datetime import timedelta
from pathlib import Path

from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from app.core.env import env_float, env_int
from app.services.retained_scalar_reconcile import reconcile_scalar_reservations
from app.services.retained_storage import ReservationReconciliation, reconcile_upload_reservations
from app.services.staged_source_files import sweep_expired_staged_files

logger = logging.getLogger(__name__)

DEFAULT_SWEEP_SECONDS = 3600.0
DEFAULT_AGE_HOURS = 24


def sweep_settings() -> tuple[float, timedelta]:
    """Return the sweep interval and the reservation age the sweep acts on."""
    interval = env_float(
        "RESERVATION_SWEEP_INTERVAL_SECONDS",
        default=DEFAULT_SWEEP_SECONDS,
        minimum=0,
        blank="parse",
    )
    hours = env_int(
        "RESERVATION_SWEEP_AGE_HOURS",
        default=DEFAULT_AGE_HOURS,
        minimum=0,
        blank="parse",
    )
    return interval, timedelta(hours=hours)


def reservation_deadline() -> timedelta:
    """Return how long an active reservation may live before its owner's sweep has run on it."""
    interval, age = sweep_settings()
    return age + timedelta(seconds=interval)


def sweep_once(
    bind: Engine, *, storage_root: Path, older_than: timedelta
) -> list[ReservationReconciliation]:
    """Remove expired staged source files, then apply the reconcile, and log both.

    The reconcile is the one ``make retained-reconcile RECONCILE_ARGS='--apply'`` runs.
    """
    settings = {"storage_root": storage_root, "older_than": older_than, "apply": True}
    try:
        for path in sweep_expired_staged_files(bind, storage_root):
            logger.info("Expired staged source file %s removed", path)
        results = [
            *reconcile_upload_reservations(bind, **settings),
            *reconcile_scalar_reservations(bind, **settings),
        ]
    except (SQLAlchemyError, OSError):
        logger.exception("Storage reservation sweep failed; retrying on the next interval")
        return []
    for result in results:
        if result.outcome == "needs_operator":
            logger.warning(
                "%s reservation %s needs an operator: %s",
                result.purpose,
                result.reservation_id,
                result.reason,
            )
        else:
            logger.info(
                "%s reservation %s %s; removed %s",
                result.purpose,
                result.reservation_id,
                result.outcome,
                list(result.removed_paths),
            )
    return results


def run_until_stopped(
    bind: Engine,
    stopping: threading.Event,
    *,
    storage_root: Path,
    interval_seconds: float,
    older_than: timedelta,
) -> None:
    """Sweep at start and then every ``interval_seconds`` until ``stopping`` is set."""
    while not stopping.is_set():
        sweep_once(bind, storage_root=storage_root, older_than=older_than)
        stopping.wait(interval_seconds)
