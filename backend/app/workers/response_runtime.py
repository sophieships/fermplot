"""Response runtime service: one watchdog process that keeps its two consumers running.

The watchdog runs in this process and outlives both consumers, each a subprocess
restarted when it exits: the durable job supervisor and the dedicated preview consumer.
All three share the service instance identity, the PID namespace and the configured
retained volume, and each declares the physical footprint it may take. Startup refuses a
host without pidfd.
"""

from __future__ import annotations

import logging
import os
import signal
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

from app.services.retained_storage import MAX_RETAINED_BYTES
from app.services.scientific_admission import ACTIVE_LIMIT_PER_PROCESS
from app.workers.preview_supervisor import PREVIEW_ADDRESS_SPACE_BYTES, PreviewSupervisor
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
PREVIEW_MODULE = "app.workers.preview_supervisor"
SERVICE_INSTANCE_VARIABLE = "RESPONSE_SERVICE_INSTANCE_ID"
RESTART_DELAY_SECONDS = 2.0


@dataclass(frozen=True, slots=True)
class ConsumerBudget:
    """The physical footprint one response-runtime consumer may take on its host.

    Attributes:
        supervisor_processes: Long-lived processes the runtime keeps alive for it.
        concurrent_children: Contained children it may have running at once.
        child_connections: Unpooled control and science connections one child holds.
        child_address_space_bytes: Address space a child caps itself at, or None when
            its memory is bounded by its own streaming buffers instead of an rlimit.
    """

    supervisor_processes: int
    concurrent_children: int
    child_connections: int
    child_address_space_bytes: int | None


# The durable child streams into a 4 MiB chunk buffer under the 512 MiB coordinator
# budget of docs/contracts/scientific-response-jobs.md; it sets no address-space rlimit.
DURABLE_BUDGET = ConsumerBudget(
    supervisor_processes=1,
    concurrent_children=ACTIVE_LIMIT_PER_PROCESS,
    child_connections=2,
    child_address_space_bytes=None,
)
PREVIEW_BUDGET = ConsumerBudget(
    supervisor_processes=1,
    concurrent_children=1,
    child_connections=2,
    child_address_space_bytes=PREVIEW_ADDRESS_SPACE_BYTES,
)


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


def build_preview_supervisor() -> tuple[PreviewSupervisor, float, object]:
    """Construct the preview consumer from the environment; returns it, poll seconds and engine."""
    _configure_logging()
    engine = control_engine(os.environ["DATABASE_URL"], "fermplot-preview-supervisor")
    supervisor = PreviewSupervisor(
        engine,
        host=_host(),
        storage_root=_storage_root(),
        address_space_bytes=int(
            _positive_number(
                "RESPONSE_PREVIEW_ADDRESS_SPACE_BYTES",
                PREVIEW_BUDGET.child_address_space_bytes,
                integer=True,
            )
        ),
    )
    poll = _positive_number("RESPONSE_PREVIEW_POLL_SECONDS", 0.2, integer=False)
    return supervisor, poll, engine


def build_watchdog() -> tuple[ResponseWatchdog, float, object]:
    """Construct the watchdog from the environment; returns it with its interval and engine."""
    _configure_logging()
    engine = control_engine(os.environ["DATABASE_URL"], "fermplot-response-watchdog")
    interval = _positive_number("RESPONSE_WATCHDOG_INTERVAL_SECONDS", 5.0, integer=False)
    return ResponseWatchdog(engine, host=_host()), interval, engine


class _ConsumerKeeper:
    """Keep exactly ``budget.supervisor_processes`` copies of one consumer module alive."""

    def __init__(self, module: str, budget: ConsumerBudget, stopping: threading.Event) -> None:
        self.module = module
        self.budget = budget
        self._stopping = stopping
        self._process: subprocess.Popen | None = None
        self._thread = threading.Thread(
            target=self._run, name=f"{module.rsplit('.', 1)[-1]}-keeper", daemon=True
        )

    def start(self) -> None:
        """Start the keeper thread and its first consumer process."""
        self._thread.start()

    def _run(self) -> None:
        while not self._stopping.is_set():
            self._process = subprocess.Popen([sys.executable, "-m", self.module])
            code = self._process.wait()
            if self._stopping.is_set():
                break
            logger.error("%s exited with %s; restarting", self.module, code)
            self._stopping.wait(RESTART_DELAY_SECONDS)

    def stop(self) -> None:
        """Terminate the running consumer and join the keeper thread."""
        process = self._process
        if process is not None and process.poll() is None:
            process.terminate()
            process.wait(timeout=30)
        self._thread.join(timeout=5)


def main() -> int:
    """Run the watchdog here and keep the durable and preview consumers alive beside it."""
    _configure_logging()
    os.environ.setdefault(SERVICE_INSTANCE_VARIABLE, str(uuid4()))
    watchdog, interval, engine = build_watchdog()
    stopping = threading.Event()
    install_stop_signals(stopping)
    keepers = [
        _ConsumerKeeper(SUPERVISOR_MODULE, DURABLE_BUDGET, stopping),
        _ConsumerKeeper(PREVIEW_MODULE, PREVIEW_BUDGET, stopping),
    ]
    for keeper in keepers:
        keeper.start()
    try:
        run_until_stopped(watchdog, stopping, interval)
    finally:
        for keeper in keepers:
            keeper.stop()
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
