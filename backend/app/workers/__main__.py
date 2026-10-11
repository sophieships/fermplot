"""Run the durable ingestion and screening import workers and the session purge."""

from __future__ import annotations

import logging
import os
import signal
import threading

from sqlalchemy.orm import sessionmaker

from app.workers.engine import create_worker_engine
from app.workers.ingestion import DEFAULT_LEASE_SECONDS, IngestionWorker
from app.workers.screening import ScreeningImportWorker
from app.workers.session_purge import DEFAULT_SESSION_PURGE_SECONDS
from app.workers.session_purge import run_until_stopped as purge_sessions_until_stopped

logger = logging.getLogger(__name__)


def _positive_float(name: str, default: float) -> float:
    """Read a positive floating-point worker setting."""
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be a number") from exc
    if value <= 0:
        raise RuntimeError(f"{name} must be greater than zero")
    return value


def _positive_int(name: str, default: int) -> int:
    """Read a positive integer worker setting."""
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be an integer") from exc
    if value <= 0:
        raise RuntimeError(f"{name} must be greater than zero")
    return value


def main() -> int:
    """Process durable imports until SIGTERM or SIGINT requests shutdown."""
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    stopping = threading.Event()

    def request_stop(signum: int, _frame: object) -> None:
        logger.info("Signal %s received; stopping after the current ingestion", signum)
        stopping.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)

    poll_seconds = _positive_float("INGESTION_WORKER_POLL_SECONDS", 5.0)
    lease_seconds = _positive_int("INGESTION_WORKER_LEASE_SECONDS", DEFAULT_LEASE_SECONDS)
    purge_seconds = _positive_float(
        "SESSION_PURGE_INTERVAL_SECONDS", DEFAULT_SESSION_PURGE_SECONDS
    )
    engine = create_worker_engine()
    session_factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = session_factory()
    screening_db = session_factory()
    screening_worker = ScreeningImportWorker(screening_db)
    screening_thread = threading.Thread(
        target=screening_worker.run_until_stopped,
        args=(stopping,),
        kwargs={"poll_seconds": poll_seconds},
        name="screening-import-worker",
    )
    screening_thread.start()
    purge_thread = threading.Thread(
        target=purge_sessions_until_stopped,
        args=(session_factory, stopping),
        kwargs={"interval_seconds": purge_seconds},
        name="session-purge",
    )
    purge_thread.start()
    screening_exit_reported = False

    def should_stop() -> bool:
        nonlocal screening_exit_reported
        if (
            not stopping.is_set()
            and not screening_thread.is_alive()
            and not screening_exit_reported
        ):
            logger.error("Screening import worker stopped unexpectedly")
            screening_exit_reported = True
        return stopping.is_set()

    try:
        worker = IngestionWorker(
            db,
            lease_seconds=lease_seconds,
            heartbeat_session_factory=session_factory,
        )
        logger.info("Ingestion worker started")
        worker.run_until_stopped(
            should_stop,
            poll_seconds=poll_seconds,
            actor="ingestion-worker",
        )
        logger.info("Ingestion worker stopped")
    finally:
        stopping.set()
        screening_thread.join()
        purge_thread.join()
        screening_db.close()
        db.close()
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
