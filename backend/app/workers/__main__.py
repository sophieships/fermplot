"""Run the ingestion worker, the session purge, the reservation sweep and the job threads."""

from __future__ import annotations

import logging
import os
import signal
import threading

from sqlalchemy.orm import sessionmaker

from app.core.attempt_policies import FAMILY_POLICIES
from app.core.env import env_float, env_int
from app.core.request_logging import configure_logging
from app.services import reservation_sweep
from app.services.upload_storage import resolve_upload_storage_dir
from app.workers.engine import create_worker_engine
from app.workers.ingestion import IngestionWorker
from app.workers.job_threads import start_job_threads
from app.workers.response_policy import require_lease_outlasts_publication
from app.workers.session_purge import DEFAULT_SESSION_PURGE_SECONDS
from app.workers.session_purge import run_until_stopped as purge_sessions_until_stopped
from app.workers.thread_death import exit_on_thread_death

logger = logging.getLogger(__name__)


def main() -> int:
    """Process durable imports and scientific jobs until SIGTERM or SIGINT requests shutdown."""
    configure_logging(os.getenv("LOG_LEVEL", "INFO").upper())
    exit_on_thread_death()
    require_lease_outlasts_publication()
    stopping = threading.Event()

    def request_stop(signum: int, _frame: object) -> None:
        # Set before logging: a signal that lands mid-write to stderr makes this log call
        # raise, and the interrupted log call swallows the error.
        stopping.set()
        logger.info("Signal %s received; stopping after the current ingestion and jobs", signum)

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)

    poll_seconds = env_float(
        "INGESTION_WORKER_POLL_SECONDS",
        default=5.0,
        minimum=0,
        blank="parse",
    )
    lease_seconds = env_int(
        "INGESTION_WORKER_LEASE_SECONDS",
        default=FAMILY_POLICIES["ingestion"].lease_seconds,
        minimum=0,
        blank="parse",
    )
    purge_seconds = env_float(
        "SESSION_PURGE_INTERVAL_SECONDS",
        default=DEFAULT_SESSION_PURGE_SECONDS,
        minimum=0,
        blank="parse",
    )
    engine = create_worker_engine()
    session_factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = session_factory()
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
    job_threads, job_engines = start_job_threads(stopping)
    try:
        worker = IngestionWorker(
            db,
            lease_seconds=lease_seconds,
            heartbeat_session_factory=session_factory,
        )
        logger.info("Ingestion worker started")
        worker.run_until_stopped(
            stopping.is_set,
            poll_seconds=poll_seconds,
            actor="ingestion-worker",
        )
        logger.info("Ingestion worker stopped")
    finally:
        stopping.set()
        purge_thread.join()
        sweep_thread.join()
        for thread in job_threads:
            thread.join()
        for job_engine in job_engines:
            job_engine.dispose()
        db.close()
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
