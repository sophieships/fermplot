"""Run the job threads, system recompute, session purge and reservation sweep."""

from __future__ import annotations

import logging
import os
import signal
import threading

from sqlalchemy.orm import sessionmaker

from app.core.env import env_float
from app.core.request_logging import configure_logging
from app.services import reservation_sweep
from app.services.audit_context import is_audit_strict
from app.services.upload_storage import resolve_upload_storage_dir
from app.workers.engine import create_worker_engine
from app.workers.job_threads import start_job_threads
from app.workers.response_policy import require_lease_outlasts_publication
from app.workers.session_purge import DEFAULT_SESSION_PURGE_SECONDS
from app.workers.session_purge import run_until_stopped as purge_sessions_until_stopped
from app.workers.thread_death import exit_on_thread_death

logger = logging.getLogger(__name__)


def main() -> int:
    """Run background jobs until SIGTERM or SIGINT requests shutdown."""
    configure_logging(os.getenv("LOG_LEVEL", "INFO").upper())
    exit_on_thread_death()
    require_lease_outlasts_publication()
    is_audit_strict()
    stopping = threading.Event()

    def request_stop(signum: int, _frame: object) -> None:
        # Set before logging: a signal that lands mid-write to stderr makes this log call
        # raise, and the interrupted log call swallows the error.
        stopping.set()
        logger.info("Signal %s received; stopping after the current jobs", signum)

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)

    purge_seconds = env_float(
        "SESSION_PURGE_INTERVAL_SECONDS",
        default=DEFAULT_SESSION_PURGE_SECONDS,
        minimum=0,
        blank="parse",
    )
    sweep_interval, sweep_age = reservation_sweep.sweep_settings()
    storage_root = resolve_upload_storage_dir()
    engine = create_worker_engine()
    started: list[threading.Thread] = []
    try:
        session_factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
        purge_thread = threading.Thread(
            target=purge_sessions_until_stopped,
            args=(session_factory, stopping),
            kwargs={"interval_seconds": purge_seconds},
            name="session-purge",
        )
        sweep_thread = threading.Thread(
            target=reservation_sweep.run_until_stopped,
            args=(engine, stopping),
            kwargs={
                "storage_root": storage_root,
                "interval_seconds": sweep_interval,
                "older_than": sweep_age,
            },
            name="reservation-sweep",
        )
        for thread in (purge_thread, sweep_thread):
            thread.start()
            started.append(thread)
        job_threads, job_engines = start_job_threads(stopping, recompute_engine=engine)
        logger.info("Worker started")
        stopping.wait()
        for thread in job_threads:
            thread.join()
        for job_engine in job_engines:
            job_engine.dispose()
        logger.info("Worker stopped")
    finally:
        stopping.set()
        for thread in started:
            thread.join()
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
