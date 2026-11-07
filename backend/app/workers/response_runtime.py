"""Response runtime service: one watchdog process that keeps its three consumers running.

The watchdog runs in this process and outlives every consumer, each a subprocess
restarted when it exits: the durable scalar supervisor, the dedicated preview consumer
and the artifact materialization consumer. All of them share the service instance
identity, the PID namespace and the configured retained volume. Each consumer runs at
most one contained child at a time under its own address-space cap. Startup refuses a
host without pidfd.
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

from app.core.attempt_policies import FAMILY_POLICIES
from app.core.env import env_float, env_int
from app.services.retained_storage import MAX_RETAINED_BYTES
from app.workers.artifact_supervisor import ARTIFACT_CONSUMER
from app.workers.preview_supervisor import (
    HANDSHAKE_TIMEOUT_SECONDS,
    PREVIEW_ADDRESS_SPACE_BYTES,
    PreviewSupervisor,
)
from app.workers.process_identity import HostIdentity, require_linux_pidfd
from app.workers.response_child import PUBLICATION_BUDGET_MS
from app.workers.response_control import control_engine
from app.workers.response_supervisor import ResponseSupervisor, response_consumer
from app.workers.response_watchdog import ResponseWatchdog, run_until_stopped

logger = logging.getLogger(__name__)
SUPERVISOR_MODULE = "app.workers.response_supervisor"
PREVIEW_MODULE = "app.workers.preview_supervisor"
ARTIFACT_MODULE = "app.workers.artifact_supervisor"
SERVICE_INSTANCE_VARIABLE = "RESPONSE_SERVICE_INSTANCE_ID"
RESTART_DELAY_SECONDS = 2.0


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


def _lease_and_heartbeat_seconds() -> tuple[int, float]:
    policy = FAMILY_POLICIES["response"]
    lease = env_int(
        "RESPONSE_ATTEMPT_LEASE_SECONDS", default=policy.lease_seconds, minimum=0,
        blank="default", invalid="must be a n integer",
    )
    heartbeat = env_float(
        "RESPONSE_HEARTBEAT_SECONDS", default=policy.heartbeat_seconds, minimum=0,
        blank="default", invalid="must be a  number",
    )
    return lease, heartbeat


def require_lease_outlasts_publication() -> None:
    """Refuse a lease that lapses while a publication holds the attempt row past one heartbeat.

    Raises:
        RuntimeError: When the lease is not longer than the publication lock bound plus
            one heartbeat interval.
    """
    lease, heartbeat = _lease_and_heartbeat_seconds()
    publication = PUBLICATION_BUDGET_MS / 1000
    if not lease > publication + heartbeat:
        raise RuntimeError(
            f"RESPONSE_ATTEMPT_LEASE_SECONDS {lease} must be longer than the {publication:g} s"
            f" publication lock bound plus RESPONSE_HEARTBEAT_SECONDS {heartbeat:g}"
        )


def build_supervisor() -> tuple[ResponseSupervisor, float, object]:
    """Construct the supervisor from the environment; returns it with poll seconds and engine."""
    _configure_logging()
    engine = control_engine(os.environ["DATABASE_URL"], "fermplot-response-supervisor")
    policy = FAMILY_POLICIES["response"]
    lease_seconds, heartbeat_seconds = _lease_and_heartbeat_seconds()
    consumer = response_consumer(
        _storage_root(),
        env_int("RESPONSE_MAX_RETAINED_BYTES", default=MAX_RETAINED_BYTES, minimum=0,
                blank="default", invalid="must be a n integer"),
    )
    supervisor = ResponseSupervisor(
        engine,
        host=_host(),
        consumer=consumer,
        lease_seconds=lease_seconds,
        heartbeat_seconds=heartbeat_seconds,
        sql_deadline_seconds=env_int(
            "RESPONSE_SQL_DEADLINE_SECONDS", default=policy.sql_deadline_seconds, minimum=0,
            blank="default", invalid="must be a n integer",
        ),
        wall_deadline_seconds=env_int(
            "RESPONSE_WALL_DEADLINE_SECONDS", default=policy.wall_deadline_seconds, minimum=0,
            blank="default", invalid="must be a n integer",
        ),
        address_space_bytes=env_int(
            "RESPONSE_ADDRESS_SPACE_BYTES", default=consumer.address_space_bytes, minimum=0,
            blank="default", invalid="must be a n integer",
        ),
    )
    poll = env_float("RESPONSE_SUPERVISOR_POLL_SECONDS", default=5.0, minimum=0,
                     blank="default", invalid="must be a  number")
    return supervisor, poll, engine


def build_preview_supervisor() -> tuple[PreviewSupervisor, float, object]:
    """Construct the preview consumer from the environment; returns it, poll seconds and engine."""
    _configure_logging()
    engine = control_engine(os.environ["DATABASE_URL"], "fermplot-preview-supervisor")
    supervisor = PreviewSupervisor(
        engine,
        host=_host(),
        storage_root=_storage_root(),
        address_space_bytes=env_int(
            "RESPONSE_PREVIEW_ADDRESS_SPACE_BYTES", default=PREVIEW_ADDRESS_SPACE_BYTES,
            minimum=0, blank="default", invalid="must be a n integer",
        ),
        handshake_seconds=env_float(
            "RESPONSE_PREVIEW_HANDSHAKE_SECONDS", default=HANDSHAKE_TIMEOUT_SECONDS,
            minimum=0, blank="default", invalid="must be a  number",
        ),
    )
    poll = env_float("RESPONSE_PREVIEW_POLL_SECONDS", default=0.2, minimum=0,
                     blank="default", invalid="must be a  number")
    return supervisor, poll, engine


def build_artifact_supervisor() -> tuple[ResponseSupervisor, float, object]:
    """Construct the artifact consumer from the environment; returns it, poll seconds and engine."""
    _configure_logging()
    engine = control_engine(os.environ["DATABASE_URL"], "fermplot-artifact-supervisor")
    policy = FAMILY_POLICIES["artifact"]
    supervisor = ResponseSupervisor(
        engine,
        host=_host(),
        consumer=ARTIFACT_CONSUMER,
        lease_seconds=policy.lease_seconds,
        heartbeat_seconds=policy.heartbeat_seconds,
        sql_deadline_seconds=policy.sql_deadline_seconds,
        wall_deadline_seconds=policy.wall_deadline_seconds,
        address_space_bytes=env_int(
            "ARTIFACT_ADDRESS_SPACE_BYTES", default=ARTIFACT_CONSUMER.address_space_bytes,
            minimum=0, blank="default", invalid="must be a n integer",
        ),
    )
    poll = env_float("ARTIFACT_SUPERVISOR_POLL_SECONDS", default=2.0, minimum=0,
                     blank="default", invalid="must be a  number")
    return supervisor, poll, engine


def build_watchdog() -> tuple[ResponseWatchdog, float, object]:
    """Construct the watchdog from the environment; returns it with its interval and engine."""
    _configure_logging()
    engine = control_engine(os.environ["DATABASE_URL"], "fermplot-response-watchdog")
    interval = env_float("RESPONSE_WATCHDOG_INTERVAL_SECONDS", default=5.0, minimum=0,
                         blank="default", invalid="must be a  number")
    return ResponseWatchdog(engine, host=_host()), interval, engine


class _ConsumerKeeper:
    """Keep one process of a consumer module running, restarting it when it exits."""

    def __init__(self, module: str, stopping: threading.Event) -> None:
        self.module = module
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
    """Run the watchdog here and keep the three consumers alive beside it."""
    _configure_logging()
    require_lease_outlasts_publication()
    os.environ.setdefault(SERVICE_INSTANCE_VARIABLE, str(uuid4()))
    watchdog, interval, engine = build_watchdog()
    stopping = threading.Event()
    install_stop_signals(stopping)
    keepers = [
        _ConsumerKeeper(SUPERVISOR_MODULE, stopping),
        _ConsumerKeeper(PREVIEW_MODULE, stopping),
        _ConsumerKeeper(ARTIFACT_MODULE, stopping),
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
