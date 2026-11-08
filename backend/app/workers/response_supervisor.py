"""Claim attempts and run each in a contained, identity-verified child.

One supervisor class serves the response job consumer and the artifact materialization
consumer; a ``Consumer`` supplies the parts that differ. The supervisor owns the child's
pidfd, heartbeats the attempt on its own control connection, and terminates the child
through that pidfd when the lease, deadline or a cancellation refuses further work. It
never holds a claimed row while waiting on the child.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from time import monotonic
from typing import Any

from sqlalchemy import Engine, select as sql_select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.attempt_policies import FAMILY_POLICIES
from app.core.clock import database_now
from app.core.response_job_status import ResponseFailureCode
from app.kernel.database_waits import is_lock_timeout_error
from app.models.domain import ResponseJobAttempt
from app.services.attempt_state import DEADLINE_EXCEEDED, LEASE_EXPIRED, lapse
from app.workers.attempt_updates import bound_control_session
from app.workers.child_process import FramedReader, ensure_child_exit
from app.workers.process_identity import ChildHandle, HostIdentity, process_start_ticks
from app.workers.response_control import (
    PUBLISHED,
    ClaimedAttempt,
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
# The child's work may map 512 MiB beyond what its imports hold. Evidence streams through
# a 4 MiB chunk buffer, so needing more indicates accumulated data rather than streaming.
CHILD_WORK_ADDRESS_SPACE_BYTES = 512 * 1024**2


def _has_null_text(value: object) -> bool:
    if isinstance(value, str):
        return "\x00" in value
    if isinstance(value, dict):
        return any(_has_null_text(key) or _has_null_text(item) for key, item in value.items())
    if isinstance(value, list):
        return any(_has_null_text(item) for item in value)
    return False


@dataclass(frozen=True)
class Consumer:
    """The parts of supervision that differ between attempt types.

    ``heartbeat`` returns a refusal code, ``PUBLISHED`` once the attempt has finished
    published and needs no further renewal, or None while the attempt may continue.
    ``lapse`` names the bound the database records as having run out first, if any.
    """

    child_module: str
    work_address_space_bytes: int
    claim_next: Callable[..., Any]
    descriptor: Callable[[Any], dict]
    record_child_identity: Callable[..., bool]
    heartbeat: Callable[[Engine, Any, int], str | None]
    lapse: Callable[[Engine, Any], str | None]
    stop_backend: Callable[[Engine, Any, bool], bool]
    report_valid: Callable[[dict], bool]
    finalize: Callable[..., str | None]


class ResponseSupervisor:
    """One attempt at a time, each in a child whose identity is persisted before GO."""

    def __init__(
        self,
        engine: Engine,
        *,
        host: HostIdentity,
        consumer: Consumer,
        lease_seconds: int = FAMILY_POLICIES["response"].lease_seconds,
        heartbeat_seconds: float = FAMILY_POLICIES["response"].heartbeat_seconds,
        python: str = sys.executable,
        child_module: str | None = None,
        sql_deadline_seconds: int = FAMILY_POLICIES["response"].sql_deadline_seconds,
        wall_deadline_seconds: int = FAMILY_POLICIES["response"].wall_deadline_seconds,
        work_address_space_bytes: int | None = None,
    ) -> None:
        self._engine = engine
        self._host = host
        self._consumer = consumer
        self._lease_seconds = lease_seconds
        self._heartbeat_seconds = heartbeat_seconds
        self._python = python
        self._child_module = child_module or consumer.child_module
        self._sql_deadline_seconds = sql_deadline_seconds
        self._wall_deadline_seconds = wall_deadline_seconds
        self._work_address_space_bytes = (
            work_address_space_bytes or consumer.work_address_space_bytes
        )
        self._stopping = threading.Event()
        self._start_ticks = process_start_ticks(os.getpid())
        if self._start_ticks is None:
            raise RuntimeError("supervisor process identity is unavailable")

    def run_once(self) -> bool:
        """Claim and run one attempt; return whether any job was claimed."""
        with Session(self._engine) as db:
            claimed = self._consumer.claim_next(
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

    def run_until_stopped(self, stopping: threading.Event, *, poll_seconds: float) -> None:
        """Run attempts until ``stopping`` is set, which also ends a running attempt."""
        self._stopping = stopping
        while not stopping.is_set():
            if not self.run_once():
                stopping.wait(poll_seconds)

    def run_attempt(self, claimed: Any) -> None:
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
        exited = backend_confirmed = False
        handle = ChildHandle.open(process.pid)
        try:
            if handle is None:
                refusal = "child_start_failed"
            else:
                report, refusal = self._gate_and_monitor(process, handle, claimed)
        except BrokenPipeError:
            refusal = "child_start_failed"
        except BaseException:
            logger.exception("Supervisor failed during attempt %s", claimed.attempt_id)
            refusal = "supervisor_lost"
            raise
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
        self, process: subprocess.Popen, handle: ChildHandle, claimed: Any
    ) -> tuple[dict | None, str | None]:
        with Session(self._engine) as db:
            moment = database_now(db)
        started = monotonic()
        deadline = started + max((claimed.wall_deadline_at - moment).total_seconds(), 0)
        sql_deadline = started + (claimed.sql_deadline_at - moment).total_seconds()
        # CLOCK_MONOTONIC is one clock for every process on the host, so the child counts
        # down to this same deadline and no host wall clock enters either side.
        descriptor = {
            **self._consumer.descriptor(claimed),
            "work_address_space_bytes": self._work_address_space_bytes,
            "wall_deadline_monotonic": deadline,
        }
        poll = self._control_poll(claimed, deadline, sql_deadline)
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
        except (ValueError, RecursionError):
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
            recorded = self._consumer.record_child_identity(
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
            # The child's wall timer ends it at the deadline, so its silent exit can come first.
            overran = refusal is None and monotonic() >= deadline
            if refusal == "frame_deadline_exceeded" or overran:
                return None, "deadline_exceeded"
            if refusal in {"frame_too_large", "frame_incomplete"}:
                return None, "internal_error"
            return None, refusal
        try:
            report = json.loads(line)
            json.dumps(report, allow_nan=False, ensure_ascii=False).encode("utf-8")
            if not isinstance(report, dict) or not self._consumer.report_valid(report):
                return None, "internal_error"
        except (ValueError, RecursionError):
            return None, "internal_error"
        if report.get("outcome") == PUBLISHED:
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
        self, claimed: Any, deadline: float, sql_deadline: float
    ) -> Callable[[], str | None]:
        next_heartbeat = monotonic()
        published = False
        backend_cancelled = backend_settled = False

        def poll() -> str | None:
            nonlocal sql_deadline, next_heartbeat, backend_cancelled, backend_settled
            nonlocal published
            if self._stopping.is_set():
                return "worker_stopped"
            moment = monotonic()
            if moment >= deadline:
                return "deadline_exceeded"
            if not backend_settled and moment >= sql_deadline:
                # The original SQL deadline remains active throughout both frames.
                backend_settled = self._stop_backend(claimed, terminate=backend_cancelled)
                backend_cancelled = True
                sql_deadline = monotonic() + TERMINATE_GRACE_SECONDS
            if not published and moment >= next_heartbeat:
                try:
                    reason = self._consumer.heartbeat(self._engine, claimed, self._lease_seconds)
                except DBAPIError as exc:
                    if not is_lock_timeout_error(exc):
                        raise
                    logger.warning("Missed a heartbeat for attempt %s", claimed.attempt_id)
                    reason = None
                if reason == PUBLISHED:
                    published = True
                elif reason is not None:
                    return reason
                next_heartbeat = monotonic() + self._heartbeat_seconds
            return None

        return poll

    def _at_deadline(self, claimed: Any) -> str:
        """Name a lapse the local deadline caught; the database says if the lease ran out first."""
        try:
            lapsed = self._consumer.lapse(self._engine, claimed)
        except DBAPIError:
            logger.exception(
                "Lapse unread for attempt %s; recorded at its deadline", claimed.attempt_id
            )
            return DEADLINE_EXCEEDED
        return LEASE_EXPIRED if lapsed == LEASE_EXPIRED else DEADLINE_EXCEEDED

    def _stop_backend(self, claimed: Any, *, terminate: bool) -> bool:
        try:
            return self._consumer.stop_backend(self._engine, claimed, terminate)
        except DBAPIError:
            logger.exception(
                "Backend stop unconfirmed for attempt %s; recovery retained", claimed.attempt_id
            )
            return False

    def _finalise(
        self,
        claimed: Any,
        report: dict | None,
        refusal: str | None,
        exited: bool,
        backend_confirmed: bool,
    ) -> None:
        detail = None
        if refusal == DEADLINE_EXCEEDED:
            code = self._at_deadline(claimed)
        elif refusal is not None:
            code = refusal
        elif report is None:
            code = "internal_error"
        elif report.get("outcome") == PUBLISHED:
            code = PUBLISHED
        else:
            code, detail = report["code"], report.get("detail")
        with Session(self._engine) as db:
            state = self._consumer.finalize(
                db,
                claimed,
                attempt_id=claimed.attempt_id,
                token=claimed.token,
                code=code,
                detail=detail,
                exit_confirmed=exited,
                backend_confirmed=backend_confirmed,
            )
            db.commit()
        if state is None:
            logger.warning("Attempt %s was already finalised by another owner", claimed.attempt_id)
        else:
            logger.info("Attempt %s ended with %s; state now %s", claimed.attempt_id, code, state)


def _attempt_at_database_time(
    engine: Engine, claimed: ClaimedAttempt
) -> tuple[ResponseJobAttempt, datetime]:
    with Session(engine) as db:
        bound_control_session(db)
        attempt = db.execute(
            sql_select(ResponseJobAttempt).where(ResponseJobAttempt.id == claimed.attempt_id)
        ).scalar_one()
        moment = database_now(db)
        db.expunge(attempt)
    return attempt, moment


def _lapse(engine: Engine, claimed: ClaimedAttempt) -> str | None:
    return lapse(*_attempt_at_database_time(engine, claimed))


def _refusal_reason(engine: Engine, claimed: ClaimedAttempt) -> str | None:
    attempt, moment = _attempt_at_database_time(engine, claimed)
    if attempt.finished_at is not None and attempt.terminal_reason == PUBLISHED:
        return None
    if attempt.cancel_requested_at is not None:
        return "cancelled"
    return lapse(attempt, moment) or LEASE_EXPIRED


def _heartbeat(engine: Engine, claimed: ClaimedAttempt, _lease_seconds: int) -> str | None:
    with Session(engine) as db:
        if heartbeat_attempt(db, claimed):
            return None
    return _refusal_reason(engine, claimed) or PUBLISHED


def _stop_backend(engine: Engine, claimed: ClaimedAttempt, terminate: bool) -> bool:
    attempt, _ = _attempt_at_database_time(engine, claimed)
    with Session(engine) as db:
        confirmed = stop_registered_backend(db, attempt, terminate=terminate)
        db.commit()
    return confirmed


def _report_valid(report: dict) -> bool:
    detail = report.get("detail")
    if _has_null_text(detail):
        return False
    if report.get("outcome") == PUBLISHED:
        return type(report.get("pointer_advanced")) is bool
    return report.get("code") in _FAILURE_CODES and (detail is None or isinstance(detail, dict))


_FAILURE_CODES = frozenset(ResponseFailureCode)


def _finalize(
    db: Session, claimed: ClaimedAttempt, *, detail: dict | None, **outcome
) -> str | None:
    return finalize_attempt(
        db, job_id=claimed.job_id, detail=detail, actor_name=SUPERVISOR_ACTOR, **outcome
    )


def response_consumer(storage_root: Path, max_retained_bytes: int) -> Consumer:
    """Return the response job consumer whose children retain under ``storage_root``."""
    return Consumer(
        child_module=CHILD_MODULE,
        work_address_space_bytes=CHILD_WORK_ADDRESS_SPACE_BYTES,
        claim_next=claim_next_attempt,
        descriptor=lambda claimed: {
            "attempt": claimed.as_dict(),
            "storage_root": str(storage_root),
            "max_retained_bytes": max_retained_bytes,
        },
        record_child_identity=record_child_identity,
        heartbeat=_heartbeat,
        lapse=_lapse,
        stop_backend=_stop_backend,
        report_valid=_report_valid,
        finalize=_finalize,
    )


def run(build: Callable[[], tuple[ResponseSupervisor, float, Engine]]) -> int:
    """Run the supervisor that ``build`` constructs until SIGTERM or SIGINT."""
    from app.workers.response_runtime import install_stop_signals

    stopping = threading.Event()
    install_stop_signals(stopping)
    supervisor, poll_seconds, engine = build()
    try:
        supervisor.run_until_stopped(stopping, poll_seconds=poll_seconds)
    finally:
        engine.dispose()
    return 0


def main() -> int:
    """Run the response job consumer."""
    from app.workers.response_runtime import build_supervisor

    return run(build_supervisor)


if __name__ == "__main__":
    raise SystemExit(main())
