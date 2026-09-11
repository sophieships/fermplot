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
import subprocess
import sys
import threading
from collections.abc import Callable
from datetime import datetime, timezone
from time import monotonic
from uuid import UUID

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
from app.workers.child_process import FramedReader, ensure_child_exit
from app.workers.process_identity import ChildHandle, HostIdentity, process_start_ticks
from app.workers.response_control import bound_control_session

logger = logging.getLogger(__name__)
CHILD_MODULE = "app.workers.artifact_child"
HANDSHAKE_TIMEOUT_SECONDS = 30.0
IDENTITY_LINE_BYTES = 512
REPORT_LINE_BYTES = 16 * 1024
CONTROL_POLL_SECONDS = 0.2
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
            bufsize=0,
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
        except BrokenPipeError:
            refusal = "child_start_failed"
        finally:
            try:
                self._stop_backend(claim, terminate=False)
                exited = ensure_child_exit(
                        process, handle, grace_seconds=TERMINATE_GRACE_SECONDS,
                        kill_wait_seconds=KILL_WAIT_SECONDS,
                    )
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
        now = datetime.now(timezone.utc)
        deadline = monotonic() + max((claim.wall_deadline_at - now).total_seconds(), 0)
        poll = self._control_poll(claim, deadline)
        reader = FramedReader(process.stdout.fileno())
        process.stdin.write(json.dumps(descriptor).encode() + b"\n")
        process.stdin.flush()
        line, refusal = reader.read(
            deadline=min(deadline, monotonic() + HANDSHAKE_TIMEOUT_SECONDS),
            limit=IDENTITY_LINE_BYTES, exit_fd=handle.fd, poll=poll,
            poll_interval=min(CONTROL_POLL_SECONDS, self._heartbeat_seconds),
        )
        if line is None:
            if refusal is not None and not refusal.startswith("frame_"):
                return None, refusal
            return None, "deadline_exceeded" if monotonic() >= deadline else "child_start_failed"
        try:
            identity = json.loads(line)
        except (ValueError, UnicodeError, RecursionError):
            return None, "child_start_failed"
        if not isinstance(identity, dict):
            return None, "child_start_failed"
        if (
            type(identity.get("pid")) is not int
            or type(identity.get("start_ticks")) is not int
            or identity["pid"] != handle.pid
            or identity["start_ticks"] != handle.start_ticks
        ):
            return None, "child_identity_mismatch"
        with Session(self._engine) as db:
            recorded = record_child_identity(
                db, claim, child_pid=handle.pid, child_start_ticks=handle.start_ticks
            )
        if not recorded:
            return None, "lease_lost"
        refusal = poll()
        if refusal is not None:
            return None, refusal
        if monotonic() >= deadline:
            return None, "deadline_exceeded"
        process.stdin.write(b"GO\n")
        process.stdin.flush()
        return self._monitor(reader, handle, deadline=deadline, poll=poll)

    def _monitor(
        self, reader: FramedReader, handle: ChildHandle,
        *, deadline: float, poll: Callable[[], str | None],
    ) -> tuple[dict | None, str | None]:
        # Only the first final frame is a report; trailing output cannot replace it.
        line, refusal = reader.read(
            deadline=deadline, limit=REPORT_LINE_BYTES, exit_fd=handle.fd, poll=poll,
            poll_interval=min(CONTROL_POLL_SECONDS, self._heartbeat_seconds),
        )
        if line is None:
            if refusal == "frame_deadline_exceeded":
                return None, "deadline_exceeded"
            if refusal in {"frame_too_large", "frame_incomplete"}:
                return None, "internal_error"
            return None, refusal
        try:
            report = json.loads(line)
            json.dumps(report, allow_nan=False, ensure_ascii=False).encode("utf-8")
        except (ValueError, UnicodeError, RecursionError):
            return None, "internal_error"
        if not isinstance(report, dict):
            return None, "internal_error"
        if report.get("outcome") == PUBLISHED:
            if not isinstance(report.get("materialization_id"), str):
                return None, "internal_error"
            try:
                UUID(report["materialization_id"])
            except ValueError:
                return None, "internal_error"
            return report, None
        code = report.get("code")
        if (
            report.get("outcome") != "failed"
            or not isinstance(code, str) or not 1 <= len(code) <= 40
            or code == PUBLISHED or "\x00" in code
        ):
            return None, "internal_error"
        return report, None

    def _control_poll(
        self, claim: ArtifactClaim, deadline: float
    ) -> Callable[[], str | None]:
        now = datetime.now(timezone.utc)
        sql_deadline = monotonic() + (claim.sql_deadline_at - now).total_seconds()
        next_heartbeat = monotonic()
        backend_cancelled = backend_settled = False

        def poll() -> str | None:
            nonlocal sql_deadline, next_heartbeat, backend_cancelled, backend_settled
            moment = monotonic()
            if moment >= deadline:
                return "deadline_exceeded"
            if not backend_settled and moment >= sql_deadline:
                # The original preparation deadline remains active throughout both frames.
                backend_settled = self._stop_backend(claim, terminate=backend_cancelled)
                backend_cancelled = True
                sql_deadline = monotonic() + TERMINATE_GRACE_SECONDS
            if moment >= next_heartbeat:
                with Session(self._engine) as db:
                    heartbeat_attempt(db, claim, lease_seconds=self._lease_seconds)
                    bound_control_session(db)
                    reason = attempt_refused(db, claim)
                if reason is not None:
                    return reason
                next_heartbeat = monotonic() + self._heartbeat_seconds
            return None

        return poll

    def _stop_backend(self, claim: ArtifactClaim, *, terminate: bool) -> bool:
        try:
            with Session(self._engine) as db:
                bound_control_session(db)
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
