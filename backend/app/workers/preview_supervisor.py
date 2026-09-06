"""Claim response previews and run each in a contained, identity-verified child.

One preview at a time. The supervisor owns the child's pidfd, watches the ephemeral
control row for cancellation, and terminates the child through that pidfd when the
original deadline or a caller disconnect refuses further work. The child's report is read
in bounded chunks, never a blocking readline, so a runaway writer cannot exhaust memory.
"""

from __future__ import annotations

import logging
import os
import select
import subprocess
import sys
import threading
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.schemas.response_preview import (
    PREVIEW_PAYLOAD_BYTES,
    PreviewChildIdentity,
    PreviewChildReport,
    PreviewChildSuccess,
    PreviewClaim,
    PreviewDescriptor,
)
from app.workers.preview_control import (
    bound_control_session,
    claim_next_preview,
    finalize_preview,
    preview_refused,
    record_preview_child,
    stop_preview_backend,
)
from app.workers.process_identity import ChildHandle, HostIdentity, process_start_ticks

logger = logging.getLogger(__name__)
CHILD_MODULE = "app.workers.preview_child"
# A cold container start has to import the app before it can report its identity, so the
# default leaves room for that. It is still spent from the original deadline, never added
# to it: the handshake wait is clamped to whatever remains.
HANDSHAKE_TIMEOUT_SECONDS = 5.0
TERMINATE_GRACE_SECONDS = 2.0
KILL_WAIT_SECONDS = 5.0
REFUSAL_POLL_SECONDS = 0.2
READ_CHUNK_BYTES = 64 * 1024
IDENTITY_LINE_BYTES = 512
PREVIEW_ADDRESS_SPACE_BYTES = 1024**3
_REPORTS = TypeAdapter(PreviewChildReport)


def read_framed_report(
    output_fd: int,
    exit_fd: int,
    *,
    timeout: float,
    limit: int,
    poll: Callable[[], str | None] | None = None,
) -> tuple[bytes | None, str | None]:
    """Read one newline-framed report of at most ``limit`` bytes from a contained child.

    Returns the framed bytes, or ``(None, reason)`` when the read is refused and
    ``(None, None)`` when the child closed its pipe or exited without reporting. Reads
    are chunked and capped so a child that never writes a newline cannot exhaust memory,
    which a blocking readline over a 5 MiB payload would allow.
    """
    deadline = monotonic() + timeout
    next_poll = monotonic() + REFUSAL_POLL_SECONDS
    buffer = bytearray()
    while True:
        wait = max(0.0, min(deadline, next_poll) - monotonic())
        readable, _, _ = select.select([output_fd, exit_fd], [], [], wait)
        if output_fd in readable:
            chunk = os.read(output_fd, READ_CHUNK_BYTES)
            if not chunk:
                return None, None
            buffer.extend(chunk)
            index = buffer.find(b"\n")
            if index >= 0:
                return bytes(buffer[:index]), None
            if len(buffer) > limit:
                return None, "preview_payload_too_large"
        elif exit_fd in readable:
            return None, None
        # A child writing steadily keeps the pipe readable, so the deadline and the
        # cancellation poll are checked on every pass, not only when the read blocks.
        moment = monotonic()
        if moment >= deadline:
            return None, "preview_deadline_exceeded"
        if moment >= next_poll:
            # The interval advances whether or not anything polls, so a read with no poll
            # callback keeps a positive select timeout instead of spinning on zero.
            next_poll = moment + REFUSAL_POLL_SECONDS
            if poll is not None:
                reason = poll()
                if reason is not None:
                    return None, reason


class PreviewSupervisor:
    """One dedicated preview consumer: at most one contained child exists at a time."""

    def __init__(
        self,
        engine: Engine,
        *,
        host: HostIdentity,
        storage_root: Path,
        address_space_bytes: int = PREVIEW_ADDRESS_SPACE_BYTES,
        python: str = sys.executable,
        child_module: str = CHILD_MODULE,
        handshake_seconds: float = HANDSHAKE_TIMEOUT_SECONDS,
    ) -> None:
        self._engine = engine
        self._host = host
        self._storage_root = storage_root
        self._address_space_bytes = address_space_bytes
        self._python = python
        self._child_module = child_module
        self._handshake_seconds = handshake_seconds
        self._start_ticks = process_start_ticks(os.getpid())
        if self._start_ticks is None:
            raise RuntimeError("preview supervisor process identity is unavailable")

    def run_once(self) -> bool:
        """Claim and run one preview; return whether any was claimed."""
        with Session(self._engine) as db:
            claim = claim_next_preview(
                db,
                host=self._host,
                supervisor_pid=os.getpid(),
                supervisor_start_ticks=self._start_ticks,
            )
        if claim is None:
            return False
        self.run_preview(claim)
        return True

    def run_until_stopped(self, stopping: threading.Event, *, poll_seconds: float) -> None:
        """Run previews until ``stopping`` is set, sleeping between empty polls."""
        while not stopping.is_set():
            if not self.run_once():
                stopping.wait(poll_seconds)

    def run_preview(self, claim: PreviewClaim) -> None:
        """Start, gate, monitor and finalise one contained child for ``claim``."""
        process = subprocess.Popen(
            [self._python, "-m", self._child_module],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            env=os.environ.copy(),
        )
        report: PreviewChildSuccess | None = None
        refusal: str | None = None
        exited = backend_confirmed = False
        handle = ChildHandle.open(process.pid)
        try:
            if handle is None:
                refusal = "preview_internal_error"
            else:
                report, refusal = self._gate_and_monitor(process, handle, claim)
        except Exception:
            logger.exception("Preview %s failed in its supervisor", claim.preview_id)
            report, refusal = None, "preview_internal_error"
        finally:
            try:
                self._stop_backend(claim, terminate=False)
                exited = self._ensure_exit(process, handle)
                backend_confirmed = self._stop_backend(claim, terminate=True)
            except Exception:
                logger.exception(
                    "Containment unproven for preview %s; occupancy retained",
                    claim.preview_id,
                )
            finally:
                if handle is not None:
                    handle.close()
                # Always finalise: an unfinalised row stays claimed and occupied.
                self._finalise(claim, report, refusal, exited, backend_confirmed)

    def _gate_and_monitor(
        self, process: subprocess.Popen, handle: ChildHandle, claim: PreviewClaim
    ) -> tuple[PreviewChildSuccess | None, str | None]:
        descriptor = PreviewDescriptor(
            claim=claim,
            storage_root=str(self._storage_root),
            address_space_bytes=self._address_space_bytes,
        )
        process.stdin.write(descriptor.model_dump_json().encode() + b"\n")
        process.stdin.flush()
        remaining = (claim.deadline_at - datetime.now(timezone.utc)).total_seconds()
        line, refusal = self._read_line(
            process,
            handle,
            max(min(self._handshake_seconds, remaining), 0.0),
            IDENTITY_LINE_BYTES,
        )
        if line is None:
            return None, refusal or "preview_internal_error"
        try:
            identity = PreviewChildIdentity.model_validate_json(line)
        except ValidationError:
            return None, "preview_internal_error"
        if identity.pid != handle.pid or identity.start_ticks != handle.start_ticks:
            return None, "preview_internal_error"
        with Session(self._engine) as db:
            recorded = record_preview_child(
                db, claim, child_pid=handle.pid, child_start_ticks=handle.start_ticks
            )
        if not recorded:
            return None, "preview_cancelled"
        process.stdin.write(b"GO\n")
        process.stdin.flush()
        return self._monitor(process, handle, claim)

    def _read_line(
        self,
        process: subprocess.Popen,
        handle: ChildHandle,
        timeout: float,
        limit: int,
        *,
        claim: PreviewClaim | None = None,
    ) -> tuple[bytes | None, str | None]:
        poll = None
        if claim is not None:

            def poll() -> str | None:
                with Session(self._engine) as db:
                    return preview_refused(db, claim)

        return read_framed_report(
            process.stdout.fileno(), handle.fd, timeout=timeout, limit=limit, poll=poll
        )

    def _monitor(
        self, process: subprocess.Popen, handle: ChildHandle, claim: PreviewClaim
    ) -> tuple[PreviewChildSuccess | None, str | None]:
        remaining = (claim.deadline_at - datetime.now(timezone.utc)).total_seconds()
        line, refusal = self._read_line(
            process,
            handle,
            max(remaining, 0.0),
            PREVIEW_PAYLOAD_BYTES,
            claim=claim,
        )
        if line is None:
            return None, refusal
        try:
            report = _REPORTS.validate_json(line)
        except ValidationError:
            return None, "preview_internal_error"
        if isinstance(report, PreviewChildSuccess):
            return report, None
        return None, report.code

    def _stop_backend(self, claim: PreviewClaim, *, terminate: bool) -> bool:
        try:
            with Session(self._engine) as db:
                bound_control_session(db)
                confirmed = stop_preview_backend(
                    db, claim.preview_id, claim.token, terminate=terminate
                )
                db.commit()
            return confirmed
        except DBAPIError:
            logger.exception(
                "Backend stop unconfirmed for preview %s; occupancy retained", claim.preview_id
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
            logger.error("Preview child %s did not exit; its slot stays held", process.pid)
            return False
        return True

    def _finalise(
        self,
        claim: PreviewClaim,
        report: PreviewChildSuccess | None,
        refusal: str | None,
        exited: bool,
        backend_confirmed: bool,
    ) -> None:
        code = refusal if refusal is not None else "preview_internal_error"
        payload = None
        if report is not None:
            code, payload = "prepared", report.preview
        with Session(self._engine) as db:
            reason = finalize_preview(
                db,
                preview_id=claim.preview_id,
                token=claim.token,
                code=code,
                payload=payload,
                exit_confirmed=exited,
                backend_confirmed=backend_confirmed,
            )
            db.commit()
        if reason is None:
            logger.warning("Preview %s was already finalised by another owner", claim.preview_id)
        elif not exited or not backend_confirmed:
            logger.warning("Preview %s stays held pending containment proof", claim.preview_id)


def main() -> int:
    """Run the preview consumer loop until SIGTERM or SIGINT."""
    from app.workers.response_runtime import build_preview_supervisor, install_stop_signals

    stopping = threading.Event()
    install_stop_signals(stopping)
    supervisor, poll_seconds, engine = build_preview_supervisor()
    try:
        supervisor.run_until_stopped(stopping, poll_seconds=poll_seconds)
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
