"""Run the ingestion and screening workers, the session purge and the reservation sweep."""

from __future__ import annotations

import logging
import os
import signal
import threading

from sqlalchemy.orm import sessionmaker

from app.core.attempt_policies import FAMILY_POLICIES
from app.core.env import env_float, env_int
from app.services import reservation_sweep
from app.services.upload_storage import resolve_upload_storage_dir
from app.workers.engine import create_worker_engine
from app.workers.ingestion import IngestionWorker
from app.workers.screening import ScreeningImportWorker
from app.workers.session_purge import DEFAULT_SESSION_PURGE_SECONDS
from app.workers.session_purge import run_until_stopped as purge_sessions_until_stopped

logger = logging.getLogger(__name__)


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

    poll_seconds = env_float(
        "INGESTION_WORKER_POLL_SECONDS", default=5.0, minimum=0, blank="parse",
    )
    lease_seconds = env_int(
        "INGESTION_WORKER_LEASE_SECONDS", default=FAMILY_POLICIES["ingestion"].lease_seconds,
        minimum=0, blank="parse",
    )
    purge_seconds = env_float(
        "SESSION_PURGE_INTERVAL_SECONDS", default=DEFAULT_SESSION_PURGE_SECONDS,
        minimum=0, blank="parse",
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
    sweep_interval, sweep_age = reservation_sweep.sweep_settings()
    sweep_thread = threading.Thread(
        target=reservation_sweep.run_until_stopped,
        args=(engine, stopping),
        kwargs={
            "storage_root": resolve_upload_storage_dir(),
            "interval_seconds": sweep_interval,
            "older_than": sweep_age,
        },
        name="reservation-sweep",
    )
    sweep_thread.start()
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
        sweep_thread.join()
        screening_db.close()
        db.close()
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
