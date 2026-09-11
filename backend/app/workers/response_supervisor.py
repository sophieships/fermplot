"""Claim response jobs and run each attempt in a contained, identity-verified child.

The supervisor owns the child's pidfd, heartbeats the attempt on its own control
connection, and terminates the child through that pidfd when the lease, deadline or a
cancellation refuses further work. It never holds a job row while waiting on the child.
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
from pathlib import Path
from time import monotonic

from sqlalchemy import Engine, select as sql_select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.models.domain import ResponseJobAttempt
from app.workers.child_process import FramedReader, ensure_child_exit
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
    finalize_attempt,
    heartbeat_attempt,
    record_child_identity,
    stop_registered_backend,
)

logger = logging.getLogger(__name__)
CHILD_MODULE = "app.workers.response_child"
HANDSHAKE_TIMEOUT_SECONDS = 30.0
IDENTITY_LINE_BYTES = 512
REPORT_LINE_BYTES = 16 * 1024
CONTROL_POLL_SECONDS = 0.2
TERMINATE_GRACE_SECONDS = 5.0
KILL_WAIT_SECONDS = 10.0
SUPERVISOR_ACTOR = "response-supervisor"
# The child caps its address space at 512 MiB. Evidence streams through a 4 MiB chunk
# buffer, so exceeding the ceiling indicates accumulated data rather than streaming.
CHILD_ADDRESS_SPACE_BYTES = 512 * 1024**2


def _has_null_text(value: object) -> bool:
    if isinstance(value, str):
        return "\x00" in value
    if isinstance(value, dict):
        return any(_has_null_text(key) or _has_null_text(item) for key, item in value.items())
    if isinstance(value, list):
        return any(_has_null_text(item) for item in value)
    return False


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
        address_space_bytes: int = CHILD_ADDRESS_SPACE_BYTES,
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
        self._address_space_bytes = address_space_bytes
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
            bufsize=0,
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
        except BrokenPipeError:
            refusal = "child_start_failed"
        finally:
            try:
                self._stop_backend(claimed, terminate=False)
            finally:
                try:
                    exited = ensure_child_exit(
                        process, handle, grace_seconds=TERMINATE_GRACE_SECONDS,
                        kill_wait_seconds=KILL_WAIT_SECONDS,
                    )
                    backend_confirmed = self._stop_backend(claimed, terminate=True)
                finally:
                    if handle is not None:
                        handle.close()
        self._finalise(claimed, report, refusal, exited, backend_confirmed)

    def _gate_and_monitor(
        self, process: subprocess.Popen, handle: ChildHandle, claimed: ClaimedAttempt
    ) -> tuple[dict | None, str | None]:
        descriptor = {
            "attempt": claimed.as_dict(),
            "storage_root": str(self._storage_root),
            "max_retained_bytes": self._max_retained_bytes,
            "address_space_bytes": self._address_space_bytes,
        }
        now = datetime.now(timezone.utc)
        deadline = monotonic() + max((claimed.wall_deadline_at - now).total_seconds(), 0)
        poll = self._control_poll(claimed, deadline)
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
                db, claimed, child_pid=handle.pid, child_start_ticks=handle.start_ticks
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
            if isinstance(report, dict) and _has_null_text(report.get("detail")):
                return None, "internal_error"
        except (ValueError, UnicodeError, RecursionError):
            return None, "internal_error"
        if not isinstance(report, dict):
            return None, "internal_error"
        if report.get("outcome") == PUBLISHED:
            if type(report.get("pointer_advanced")) is not bool:
                return None, "internal_error"
            return report, None
        code = report.get("code")
        if (
            report.get("outcome") != "failed"
            or not isinstance(code, str) or not 1 <= len(code) <= 40
            or code == PUBLISHED or "\x00" in code
        ):
            return None, "internal_error"
        if report.get("detail") is not None and not isinstance(report["detail"], dict):
            return None, "internal_error"
        return report, None

    def _control_poll(
        self, claimed: ClaimedAttempt, deadline: float
    ) -> Callable[[], str | None]:
        now = datetime.now(timezone.utc)
        sql_deadline = monotonic() + (claimed.sql_deadline_at - now).total_seconds()
        next_heartbeat = monotonic()
        published = False
        backend_cancelled = backend_settled = False

        def poll() -> str | None:
            nonlocal sql_deadline, next_heartbeat, backend_cancelled, backend_settled
            nonlocal published
            moment = monotonic()
            if moment >= deadline:
                return "deadline_exceeded"
            if not backend_settled and moment >= sql_deadline:
                # The original SQL deadline remains active throughout both frames.
                backend_settled = self._stop_backend(claimed, terminate=backend_cancelled)
                backend_cancelled = True
                sql_deadline = monotonic() + TERMINATE_GRACE_SECONDS
            if not published and moment >= next_heartbeat:
                with Session(self._engine) as db:
                    renewed = heartbeat_attempt(db, claimed)
                if not renewed:
                    reason = self._refusal_reason(claimed)
                    if reason is not None:
                        return reason
                    published = True
                next_heartbeat = monotonic() + self._heartbeat_seconds
            return None

        return poll

    def _attempt(self, claimed: ClaimedAttempt) -> ResponseJobAttempt:
        with Session(self._engine) as db:
            bound_control_session(db)
            attempt = db.execute(
                sql_select(ResponseJobAttempt).where(ResponseJobAttempt.id == claimed.attempt_id)
            ).scalar_one()
            db.expunge(attempt)
            return attempt

    def _stop_backend(self, claimed: ClaimedAttempt, *, terminate: bool) -> bool:
        try:
            attempt = self._attempt(claimed)
            with Session(self._engine) as db:
                confirmed = stop_registered_backend(db, attempt, terminate=terminate)
                db.commit()
            return confirmed
        except DBAPIError:
            logger.exception(
                "Backend stop unconfirmed for attempt %s; recovery retained", claimed.attempt_id
            )
            return False

    def _refusal_reason(self, claimed: ClaimedAttempt) -> str | None:
        attempt = self._attempt(claimed)
        if attempt.finished_at is not None and attempt.terminal_reason == PUBLISHED:
            return None
        if attempt.cancel_requested_at is not None:
            return "cancelled"
        if attempt.wall_deadline_at <= datetime.now(timezone.utc):
            return "deadline_exceeded"
        return "lease_expired"

    def _finalise(
        self,
        claimed: ClaimedAttempt,
        report: dict | None,
        refusal: str | None,
        exited: bool,
        backend_confirmed: bool,
    ) -> None:
        detail = None
        if refusal is not None:
            code = refusal
        elif report is None:
            code = "internal_error"
        elif report.get("outcome") == PUBLISHED:
            code = PUBLISHED
        else:
            code, detail = report["code"], report.get("detail")
        with Session(self._engine) as db:
            state = finalize_attempt(
                db,
                job_id=claimed.job_id,
                attempt_id=claimed.attempt_id,
                token=claimed.token,
                code=code,
                detail=detail,
                exit_confirmed=exited,
                backend_confirmed=backend_confirmed,
                actor_name=SUPERVISOR_ACTOR,
            )
            db.commit()
        if state is None:
            logger.warning("Attempt %s was already finalised by another owner", claimed.attempt_id)
        else:
            logger.info("Attempt %s ended with %s; job now %s", claimed.attempt_id, code, state)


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
