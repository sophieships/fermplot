"""Claim materialization requests and run each attempt in a contained child.

A third typed consumer on the response runtime, beside the durable scalar supervisor and
the preview consumer. It shares that runtime's process identity, watchdog and restart
policy, and keeps its own claim fences, heartbeat and address-space cap. It never holds a
request row while waiting on the child.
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
from time import monotonic

from sqlalchemy import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.workers.artifact_child import CHILD_ADDRESS_SPACE_BYTES, encode_claim
from app.workers.artifact_control import (
    DEFAULT_HEARTBEAT_SECONDS,
    DEFAULT_LEASE_SECONDS,
    PUBLISHED,
    SQL_DEADLINE_SECONDS,
    WALL_DEADLINE_SECONDS,
    ArtifactClaim,
    attempt_refused,
    claim_next_request,
    finalize_attempt,
    heartbeat_attempt,
    record_child_identity,
    stop_artifact_backend,
)
from app.workers.process_identity import ChildHandle, HostIdentity, process_start_ticks

logger = logging.getLogger(__name__)
CHILD_MODULE = "app.workers.artifact_child"
HANDSHAKE_TIMEOUT_SECONDS = 30.0
TERMINATE_GRACE_SECONDS = 5.0
KILL_WAIT_SECONDS = 10.0


class ArtifactSupervisor:
    """One materialization at a time, in a child whose identity is persisted before GO."""

    def __init__(
        self,
        engine: Engine,
        *,
        host: HostIdentity,
        lease_seconds: int = DEFAULT_LEASE_SECONDS,
        heartbeat_seconds: float = DEFAULT_HEARTBEAT_SECONDS,
        python: str = sys.executable,
        child_module: str = CHILD_MODULE,
        sql_deadline_seconds: int = SQL_DEADLINE_SECONDS,
        wall_deadline_seconds: int = WALL_DEADLINE_SECONDS,
        address_space_bytes: int = CHILD_ADDRESS_SPACE_BYTES,
    ) -> None:
        self._engine = engine
        self._host = host
        self._lease_seconds = lease_seconds
        self._heartbeat_seconds = heartbeat_seconds
        self._python = python
        self._child_module = child_module
        self._sql_deadline_seconds = sql_deadline_seconds
        self._wall_deadline_seconds = wall_deadline_seconds
        self._address_space_bytes = address_space_bytes
        self._start_ticks = process_start_ticks(os.getpid())
        if self._start_ticks is None:
            raise RuntimeError("artifact supervisor process identity is unavailable")

    def run_once(self) -> bool:
        """Claim and run one materialization; return whether any request was claimed."""
        with Session(self._engine) as db:
            claim = claim_next_request(
                db,
                host=self._host,
                supervisor_pid=os.getpid(),
                supervisor_start_ticks=self._start_ticks,
                lease_seconds=self._lease_seconds,
                sql_deadline_seconds=self._sql_deadline_seconds,
                wall_deadline_seconds=self._wall_deadline_seconds,
            )
        if claim is None:
            return False
        self.run_attempt(claim)
        return True

    def run_until_stopped(self, stopping: threading.Event, *, poll_seconds: float) -> None:
        """Run materializations until ``stopping`` is set, sleeping between empty polls."""
        while not stopping.is_set():
            if not self.run_once():
                stopping.wait(poll_seconds)

    def run_attempt(self, claim: ArtifactClaim) -> None:
        """Start, gate, monitor and finalise one contained child for ``claim``."""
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
        exited = backend_confirmed = False
        handle = ChildHandle.open(process.pid)
        try:
            if handle is None:
                refusal = "child_start_failed"
            else:
                report, refusal = self._gate_and_monitor(process, handle, claim)
        finally:
            try:
                self._stop_backend(claim, terminate=False)
                exited = self._ensure_exit(process, handle)
                backend_confirmed = self._stop_backend(claim, terminate=True)
            finally:
                if handle is not None:
                    handle.close()
        self._finalise(claim, report, refusal, exited, backend_confirmed)

    def _gate_and_monitor(
        self, process: subprocess.Popen, handle: ChildHandle, claim: ArtifactClaim
    ) -> tuple[dict | None, str | None]:
        descriptor = {
            "claim": encode_claim(claim),
            "address_space_bytes": self._address_space_bytes,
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
                db, claim, child_pid=handle.pid, child_start_ticks=handle.start_ticks
            )
        if not recorded:
            return None, "lease_lost"
        process.stdin.write("GO\n")
        process.stdin.flush()
        return self._monitor(process, handle, claim)

    def _read_line(
        self, process: subprocess.Popen, handle: ChildHandle, timeout: float
    ) -> str | None:
        readable, _, _ = select.select([process.stdout, handle.fd], [], [], timeout)
        if process.stdout in readable:
            line = process.stdout.readline()
            return line if line else None
        return None

    def _monitor(
        self, process: subprocess.Popen, handle: ChildHandle, claim: ArtifactClaim
    ) -> tuple[dict | None, str | None]:
        now = datetime.now(timezone.utc)
        deadline = monotonic() + max((claim.wall_deadline_at - now).total_seconds(), 0)
        sql_deadline = monotonic() + (claim.sql_deadline_at - now).total_seconds()
        next_heartbeat = monotonic() + self._heartbeat_seconds
        backend_cancelled = backend_settled = False
        while True:
            checkpoints = [deadline, next_heartbeat]
            if not backend_settled:
                checkpoints.append(sql_deadline)
            timeout = max(0.0, min(checkpoints) - monotonic())
            readable, _, _ = select.select([process.stdout, handle.fd], [], [], timeout)
            if process.stdout in readable:
                line = process.stdout.readline()
                return (json.loads(line) if line else None), None
            if handle.fd in readable:
                return None, None
            moment = monotonic()
            if moment >= deadline:
                return None, "deadline_exceeded"
            if not backend_settled and moment >= sql_deadline:
                # The original preparation deadline: cancel the registered science backend,
                # then terminate it after the grace period if it is still there.
                backend_settled = self._stop_backend(claim, terminate=backend_cancelled)
                backend_cancelled = True
                sql_deadline = moment + TERMINATE_GRACE_SECONDS
            if moment >= next_heartbeat:
                with Session(self._engine) as db:
                    renewed = heartbeat_attempt(
                        db, claim, lease_seconds=self._lease_seconds
                    )
                    reason = None if renewed else attempt_refused(db, claim)
                if not renewed and reason is not None:
                    return None, reason
                next_heartbeat = moment + self._heartbeat_seconds

    def _stop_backend(self, claim: ArtifactClaim, *, terminate: bool) -> bool:
        try:
            with Session(self._engine) as db:
                confirmed = stop_artifact_backend(
                    db, claim.attempt_id, claim.token, terminate=terminate
                )
                db.commit()
            return confirmed
        except DBAPIError:
            logger.exception(
                "Backend stop unconfirmed for attempt %s; recovery retained", claim.attempt_id
            )
            return False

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
        self,
        claim: ArtifactClaim,
        report: dict | None,
        refusal: str | None,
        exited: bool,
        backend_confirmed: bool,
    ) -> None:
        if refusal is not None:
            code = refusal
        elif report is None:
            code = "internal_error"
        elif report.get("outcome") == PUBLISHED:
            code = PUBLISHED
        else:
            code = report["code"]
        with Session(self._engine) as db:
            state = finalize_attempt(
                db,
                request_id=claim.request_id,
                attempt_id=claim.attempt_id,
                token=claim.token,
                code=code,
                exit_confirmed=exited,
                backend_confirmed=backend_confirmed,
            )
            db.commit()
        if state is None:
            logger.warning("Attempt %s was already finalised by another owner", claim.attempt_id)
        else:
            logger.info("Attempt %s ended with %s; request now %s", claim.attempt_id, code, state)


def main() -> int:
    """Run the artifact consumer loop until SIGTERM or SIGINT."""
    from app.workers.response_runtime import build_artifact_supervisor, install_stop_signals

    stopping = threading.Event()
    install_stop_signals(stopping)
    supervisor, poll_seconds, engine = build_artifact_supervisor()
    try:
        supervisor.run_until_stopped(stopping, poll_seconds=poll_seconds)
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
