"""Response runtime service: one watchdog process that keeps one supervisor running.

The watchdog runs in this process and outlives the claiming supervisor, which is a
subprocess restarted when it exits. Both share the service instance identity, the PID
namespace and the configured retained volume. Startup refuses a host without pidfd.
"""

from __future__ import annotations

import logging
import os
import signal
import subprocess
import sys
import threading
from pathlib import Path
from uuid import UUID, uuid4

from app.services.retained_storage import MAX_RETAINED_BYTES
from app.workers.process_identity import HostIdentity, require_linux_pidfd
from app.workers.response_control import (
    DEFAULT_HEARTBEAT_SECONDS,
    DEFAULT_LEASE_SECONDS,
    SQL_DEADLINE_SECONDS,
    WALL_DEADLINE_SECONDS,
    control_engine,
)
from app.workers.response_supervisor import ResponseSupervisor
from app.workers.response_watchdog import ResponseWatchdog, run_until_stopped

logger = logging.getLogger(__name__)
SUPERVISOR_MODULE = "app.workers.response_supervisor"
SERVICE_INSTANCE_VARIABLE = "RESPONSE_SERVICE_INSTANCE_ID"
RESTART_DELAY_SECONDS = 2.0


def _positive_number(name: str, default: float, *, integer: bool) -> float:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        value = int(raw) if integer else float(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be a {'n integer' if integer else ' number'}") from exc
    if value <= 0:
        raise RuntimeError(f"{name} must be greater than zero")
    return value


def install_stop_signals(stopping: threading.Event) -> None:
    """Set ``stopping`` on SIGTERM or SIGINT."""

    def request_stop(signum: int, _frame: object) -> None:
        logger.info("Signal %s received; stopping", signum)
        stopping.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)


def _configure_logging() -> None:
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )


def _storage_root() -> Path:
    root = Path(os.environ["UPLOAD_STORAGE_DIR"]).resolve()
    if not root.is_dir():
        raise RuntimeError(f"UPLOAD_STORAGE_DIR {root} is not a directory")
    return root


def _host() -> HostIdentity:
    require_linux_pidfd()
    return HostIdentity.local(UUID(os.environ[SERVICE_INSTANCE_VARIABLE]))


def build_supervisor() -> tuple[ResponseSupervisor, float, object]:
    """Construct the supervisor from the environment; returns it with poll seconds and engine."""
    _configure_logging()
    engine = control_engine(os.environ["DATABASE_URL"], "fermplot-response-supervisor")
    supervisor = ResponseSupervisor(
        engine,
        host=_host(),
        storage_root=_storage_root(),
        max_retained_bytes=int(
            _positive_number("RESPONSE_MAX_RETAINED_BYTES", MAX_RETAINED_BYTES, integer=True)
        ),
        lease_seconds=int(
            _positive_number("RESPONSE_ATTEMPT_LEASE_SECONDS", DEFAULT_LEASE_SECONDS, integer=True)
        ),
        heartbeat_seconds=_positive_number(
            "RESPONSE_HEARTBEAT_SECONDS", DEFAULT_HEARTBEAT_SECONDS, integer=False
        ),
        sql_deadline_seconds=int(
            _positive_number("RESPONSE_SQL_DEADLINE_SECONDS", SQL_DEADLINE_SECONDS, integer=True)
        ),
        wall_deadline_seconds=int(
            _positive_number(
                "RESPONSE_WALL_DEADLINE_SECONDS", WALL_DEADLINE_SECONDS, integer=True
            )
        ),
    )
    poll = _positive_number("RESPONSE_SUPERVISOR_POLL_SECONDS", 5.0, integer=False)
    return supervisor, poll, engine


def build_watchdog() -> tuple[ResponseWatchdog, float, object]:
    """Construct the watchdog from the environment; returns it with its interval and engine."""
    _configure_logging()
    engine = control_engine(os.environ["DATABASE_URL"], "fermplot-response-watchdog")
    interval = _positive_number("RESPONSE_WATCHDOG_INTERVAL_SECONDS", 5.0, integer=False)
    return ResponseWatchdog(engine, host=_host()), interval, engine


def main() -> int:
    """Run the watchdog here and keep exactly one supervisor subprocess alive."""
    _configure_logging()
    os.environ.setdefault(SERVICE_INSTANCE_VARIABLE, str(uuid4()))
    watchdog, interval, engine = build_watchdog()
    stopping = threading.Event()
    install_stop_signals(stopping)
    supervisor: subprocess.Popen | None = None

    def keep_supervisor() -> None:
        nonlocal supervisor
        while not stopping.is_set():
            supervisor = subprocess.Popen([sys.executable, "-m", SUPERVISOR_MODULE])
            code = supervisor.wait()
            if stopping.is_set():
                break
            logger.error("Supervisor exited with %s; restarting", code)
            stopping.wait(RESTART_DELAY_SECONDS)

    keeper = threading.Thread(target=keep_supervisor, name="supervisor-keeper", daemon=True)
    keeper.start()
    try:
        run_until_stopped(watchdog, stopping, interval)
    finally:
        if supervisor is not None and supervisor.poll() is None:
            supervisor.terminate()
            supervisor.wait(timeout=30)
        keeper.join(timeout=5)
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
