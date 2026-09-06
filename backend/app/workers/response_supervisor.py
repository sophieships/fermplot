"""Claim response jobs and run each attempt in a contained, identity-verified child.

The supervisor owns the child's pidfd, heartbeats the attempt on its own control
connection, and terminates the child through that pidfd when the lease, deadline or a
cancellation refuses further work. It never holds a job row while waiting on the child.
"""

from __future__ import annotations

import json
import logging
import os
import select
import subprocess
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic

from sqlalchemy import Engine, select as sql_select
from sqlalchemy.orm import Session

from app.models.domain import ResponseJobAttempt
from app.workers.process_identity import ChildHandle, HostIdentity, process_start_ticks
from app.workers.response_control import (
    DEFAULT_HEARTBEAT_SECONDS,
    DEFAULT_LEASE_SECONDS,
    PUBLISHED,
    SQL_DEADLINE_SECONDS,
    WALL_DEADLINE_SECONDS,
    ClaimedAttempt,
    bound_control_session,
    claim_next_attempt,
    finish_attempt,
    heartbeat_attempt,
    record_child_identity,
    record_job_failure,
)

logger = logging.getLogger(__name__)
CHILD_MODULE = "app.workers.response_child"
HANDSHAKE_TIMEOUT_SECONDS = 30.0
TERMINATE_GRACE_SECONDS = 5.0
KILL_WAIT_SECONDS = 10.0
SUPERVISOR_ACTOR = "response-supervisor"


class ResponseSupervisor:
    """One attempt at a time, each in a child whose identity is persisted before GO."""

    def __init__(
        self,
        engine: Engine,
        *,
        host: HostIdentity,
        storage_root: Path,
        max_retained_bytes: int,
        lease_seconds: int = DEFAULT_LEASE_SECONDS,
        heartbeat_seconds: float = DEFAULT_HEARTBEAT_SECONDS,
        python: str = sys.executable,
        child_module: str = CHILD_MODULE,
        sql_deadline_seconds: int = SQL_DEADLINE_SECONDS,
        wall_deadline_seconds: int = WALL_DEADLINE_SECONDS,
    ) -> None:
        self._engine = engine
        self._host = host
        self._storage_root = storage_root
        self._max_retained_bytes = max_retained_bytes
        self._lease_seconds = lease_seconds
        self._heartbeat_seconds = heartbeat_seconds
        self._python = python
        self._child_module = child_module
        self._sql_deadline_seconds = sql_deadline_seconds
        self._wall_deadline_seconds = wall_deadline_seconds
        self._start_ticks = process_start_ticks(os.getpid())
        if self._start_ticks is None:
            raise RuntimeError("supervisor process identity is unavailable")

    def run_once(self) -> bool:
        """Claim and run one attempt; return whether any job was claimed."""
        with Session(self._engine) as db:
            claimed = claim_next_attempt(
                db,
                host=self._host,
                supervisor_pid=os.getpid(),
                supervisor_start_ticks=self._start_ticks,
                lease_seconds=self._lease_seconds,
                sql_deadline_seconds=self._sql_deadline_seconds,
                wall_deadline_seconds=self._wall_deadline_seconds,
            )
        if claimed is None:
            return False
        self.run_attempt(claimed)
        return True

    def run_until_stopped(self, stopping, *, poll_seconds: float) -> None:
        """Run attempts until ``stopping`` is set, sleeping between empty polls."""
        while not stopping.is_set():
            if not self.run_once():
                stopping.wait(poll_seconds)

    def run_attempt(self, claimed: ClaimedAttempt) -> None:
        """Start, gate, monitor and finalise one contained child for ``claimed``."""
        process = subprocess.Popen(
            [self._python, "-m", self._child_module],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            bufsize=1,
            env=os.environ.copy(),
        )
        report: dict | None = None
        refusal: str | None = None
        handle = ChildHandle.open(process.pid)
        try:
            if handle is None:
                refusal = "child_start_failed"
            else:
                report, refusal = self._gate_and_monitor(process, handle, claimed)
        finally:
            exited = self._ensure_exit(process, handle)
            if handle is not None:
                handle.close()
        self._finalise(claimed, report, refusal, exited)

    def _gate_and_monitor(
        self, process: subprocess.Popen, handle: ChildHandle, claimed: ClaimedAttempt
    ) -> tuple[dict | None, str | None]:
        descriptor = {
            "attempt": claimed.as_dict(),
            "storage_root": str(self._storage_root),
            "max_retained_bytes": self._max_retained_bytes,
        }
        process.stdin.write(json.dumps(descriptor) + "\n")
        process.stdin.flush()
        line = self._read_line(process, handle, HANDSHAKE_TIMEOUT_SECONDS)
        if line is None:
            return None, "child_start_failed"
        identity = json.loads(line)
        if identity.get("pid") != handle.pid or identity.get("start_ticks") != handle.start_ticks:
            return None, "child_identity_mismatch"
        with Session(self._engine) as db:
            recorded = record_child_identity(
                db, claimed, child_pid=handle.pid, child_start_ticks=handle.start_ticks
            )
        if not recorded:
            return None, "lease_lost"
        process.stdin.write("GO\n")
        process.stdin.flush()
        return self._monitor(process, handle, claimed)

    def _read_line(
        self, process: subprocess.Popen, handle: ChildHandle, timeout: float
    ) -> str | None:
        readable, _, _ = select.select([process.stdout, handle.fd], [], [], timeout)
        if process.stdout in readable:
            line = process.stdout.readline()
            return line if line else None
        return None

    def _monitor(
        self, process: subprocess.Popen, handle: ChildHandle, claimed: ClaimedAttempt
    ) -> tuple[dict | None, str | None]:
        remaining = (claimed.wall_deadline_at - datetime.now(timezone.utc)).total_seconds()
        deadline = monotonic() + max(remaining, 0)
        next_heartbeat = monotonic() + self._heartbeat_seconds
        while True:
            timeout = max(0.0, min(next_heartbeat, deadline) - monotonic())
            readable, _, _ = select.select([process.stdout, handle.fd], [], [], timeout)
            if process.stdout in readable:
                line = process.stdout.readline()
                return (json.loads(line) if line else None), None
            if handle.fd in readable:
                return None, None
            now = monotonic()
            if now >= deadline:
                return None, "deadline_exceeded"
            if now >= next_heartbeat:
                with Session(self._engine) as db:
                    renewed = heartbeat_attempt(db, claimed)
                if not renewed:
                    return None, self._refusal_reason(claimed)
                next_heartbeat = now + self._heartbeat_seconds

    def _refusal_reason(self, claimed: ClaimedAttempt) -> str:
        with Session(self._engine) as db:
            attempt = db.execute(
                sql_select(ResponseJobAttempt).where(ResponseJobAttempt.id == claimed.attempt_id)
            ).scalar_one()
            if attempt.cancel_requested_at is not None:
                return "cancelled"
            if attempt.wall_deadline_at <= datetime.now(timezone.utc):
                return "deadline_exceeded"
            return "lease_expired"

    def _ensure_exit(self, process: subprocess.Popen, handle: ChildHandle | None) -> bool:
        if process.poll() is None and handle is not None:
            handle.terminate(
                grace_seconds=TERMINATE_GRACE_SECONDS, kill_wait_seconds=KILL_WAIT_SECONDS
            )
        try:
            process.wait(timeout=KILL_WAIT_SECONDS)
        except subprocess.TimeoutExpired:
            logger.error("Child %s did not exit; its slot stays occupied", process.pid)
            return False
        return True

    def _finalise(
        self, claimed: ClaimedAttempt, report: dict | None, refusal: str | None, exited: bool
    ) -> None:
        if report is not None and report.get("outcome") == PUBLISHED and refusal is None:
            return
        code = refusal or (report["code"] if report else "internal_error")
        with Session(self._engine) as db:
            bound_control_session(db)
            if finish_attempt(db, claimed.attempt_id, reason=code, exit_confirmed=exited):
                state = record_job_failure(
                    db, claimed.job_id, code=code, actor_name=SUPERVISOR_ACTOR
                )
                logger.info("Attempt %s ended with %s; job now %s", claimed.attempt_id, code, state)
            db.commit()


def main() -> int:
    """Run the supervisor loop until SIGTERM or SIGINT."""
    from app.workers.response_runtime import build_supervisor, install_stop_signals

    stopping = threading.Event()
    install_stop_signals(stopping)
    supervisor, poll_seconds, engine = build_supervisor()
    try:
        supervisor.run_until_stopped(stopping, poll_seconds=poll_seconds)
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
