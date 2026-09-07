"""Run one report export at a time in a confined render process tree.

The coordinator alone holds database access. The render child starts in its own session,
user namespace and empty network namespace with a private data-segment and file-size
ceiling, waits for GO until its identity is recorded, and is monitored through a pidfd
against the attempt lease and the original wall deadline. When it ends for any reason,
every process still in its session is terminated and proven gone before the attempt is
finalized, and its private work directory is removed.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import logging
import os
import resource
import select
import shutil
import signal
import subprocess
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic

from sqlalchemy import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.models.domain import REPORT_EXPORT_FILE_MAX_BYTES
from app.schemas.report_publication import PublicationManifest
from app.services.artifact_canonical import canonical_digest
from app.services.command_receipts import is_bounded_wait_error
from app.workers.export_control import (
    DEFAULT_HEARTBEAT_SECONDS,
    DEFAULT_LEASE_SECONDS,
    RENDERED,
    WALL_DEADLINE_SECONDS,
    ExportClaim,
    attach_output,
    attempt_refused,
    claim_next_request,
    expire_lost_attempts,
    finalize_attempt,
    heartbeat_attempt,
    load_manifest,
    record_child_identity,
)
from app.workers.process_identity import ChildHandle, HostIdentity, process_start_ticks
from app.workers.response_control import AttemptRefused

logger = logging.getLogger(__name__)
DATA_LIMIT_BYTES = 1024**3
TERMINATE_GRACE_SECONDS = 5.0
KILL_WAIT_SECONDS = 10.0
TREE_WAIT_SECONDS = 15.0
PERMANENT_RENDER_CODES = frozenset(
    {"manifest_invalid", "output_too_large", "browser_failed", "render_failed"}
)


def confine_render_process(*, data_limit_bytes: int) -> None:
    """Confine the calling process before it executes the renderer.

    An unprivileged user namespace mapping only this uid, a fresh empty network namespace,
    a data-segment ceiling every descendant inherits (Chromium reserves more address
    space than any RLIMIT_AS would allow, so RLIMIT_DATA is the cap that works) and a
    file-size ceiling that bounds every intermediate file, not only the final read.
    """
    uid, gid = os.getuid(), os.getgid()
    os.unshare(os.CLONE_NEWUSER | os.CLONE_NEWNET)
    Path("/proc/self/setgroups").write_text("deny")
    Path("/proc/self/gid_map").write_text(f"{gid} {gid} 1")
    Path("/proc/self/uid_map").write_text(f"{uid} {uid} 1")
    resource.setrlimit(resource.RLIMIT_DATA, (data_limit_bytes, data_limit_bytes))
    resource.setrlimit(
        resource.RLIMIT_FSIZE, (REPORT_EXPORT_FILE_MAX_BYTES, REPORT_EXPORT_FILE_MAX_BYTES)
    )
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    # PR_SET_PDEATHSIG: a coordinator that dies takes its render child with it; the
    # container stopping with the coordinator is what ends the browser tree below it.
    if ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, int(signal.SIGKILL)) != 0:
        raise OSError(ctypes.get_errno(), "Cannot bind render child to its parent")


def session_members(session_id: int) -> list[tuple[int, int]]:
    """Return ``(pid, start_ticks)`` of every process whose session is ``session_id``."""
    members = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / "stat").read_text()
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
        fields = stat[stat.rindex(")") + 2 :].split()
        if int(fields[3]) == session_id:
            members.append((int(entry.name), int(fields[19])))
    return members


class ExportSupervisor:
    """One render at a time, in a confined child whose identity is persisted before GO."""

    def __init__(
        self,
        engine: Engine,
        *,
        host: HostIdentity,
        service_instance_id,
        renderer_build: str,
        render_command: list[str],
        temp_root: Path,
        renderer_profile: str = "publication-v1",
        lease_seconds: int = DEFAULT_LEASE_SECONDS,
        heartbeat_seconds: float = DEFAULT_HEARTBEAT_SECONDS,
        wall_deadline_seconds: float = WALL_DEADLINE_SECONDS,
        data_limit_bytes: int = DATA_LIMIT_BYTES,
        build_digests: dict[str, str] | None = None,
    ) -> None:
        self._engine = engine
        self.host = host
        self.service_instance_id = service_instance_id
        self.renderer_build = renderer_build
        self._render_command = render_command
        self._temp_root = temp_root
        self._renderer_profile = renderer_profile
        self._lease_seconds = lease_seconds
        self.heartbeat_seconds = heartbeat_seconds
        self._wall_deadline_seconds = wall_deadline_seconds
        self._data_limit_bytes = data_limit_bytes
        self._build_digests = dict(build_digests or {})
        self.stopping = threading.Event()
        self._start_ticks = process_start_ticks(os.getpid())
        if self._start_ticks is None:
            raise RuntimeError("export supervisor process identity is unavailable")

    def _confine(self) -> None:
        confine_render_process(
            data_limit_bytes=self._data_limit_bytes
        )

    def run_once(self) -> bool:
        """Expire lost leases, then claim and run one export; return whether one was claimed."""
        with Session(self._engine) as db:
            expire_lost_attempts(db)
            claim = claim_next_request(
                db,
                host=self.host,
                service_instance_id=self.service_instance_id,
                supervisor_pid=os.getpid(),
                supervisor_start_ticks=self._start_ticks,
                renderer_profile=self._renderer_profile,
                renderer_build=self.renderer_build,
                lease_seconds=self._lease_seconds,
                wall_deadline_seconds=self._wall_deadline_seconds,
            )
        if claim is None:
            return False
        self.run_attempt(claim)
        return True

    def run_until_stopped(self, stopping: threading.Event, *, poll_seconds: float) -> None:
        """Run exports until ``stopping`` is set, sleeping between empty polls."""
        self.stopping = stopping
        while not stopping.is_set():
            if not self.run_once():
                stopping.wait(poll_seconds)

    def probe(self) -> dict:
        """Run the renderer's self-check under the production confinement.

        Returns the parsed probe report; ``ok`` is false when the browser sandbox or the
        network isolation could not be proven on this host.
        """
        workdir = Path(tempfile.mkdtemp(dir=self._temp_root, prefix="probe-"))
        try:
            completed = subprocess.run(
                [*self._render_command, "--probe", "--work", str(workdir)],
                capture_output=True,
                text=True,
                timeout=120,
                env=self._child_environment(workdir),
                cwd=workdir,
                start_new_session=True,
                preexec_fn=self._confine,
            )
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
        report: dict = {}
        for line in completed.stdout.splitlines():
            if line.startswith("{"):
                report = json.loads(line)
        report["ok"] = completed.returncode == 0 and report.get("outcome") == "probed"
        report["stderr"] = completed.stderr[-2000:]
        return report

    def run_attempt(self, claim: ExportClaim) -> None:
        """Load, render, attach and finalize one claimed export."""
        try:
            with Session(self._engine) as db:
                manifest = load_manifest(db, claim)
        except AttemptRefused as refused:
            self._finalize(claim, refused.code, exit_confirmed=True)
            return
        workdir = Path(tempfile.mkdtemp(dir=self._temp_root, prefix=f"export-{claim.attempt_id}-"))
        try:
            code = self._render_and_attach(claim, manifest, workdir)
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
        logger.info("Attempt %s ended with %s", claim.attempt_id, code)

    def _child_environment(self, workdir: Path) -> dict[str, str]:
        return {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "HOME": str(workdir),
            "TZ": "UTC",
            "LANG": "en_US.UTF-8",
            "FERMPLOT_CHROMIUM": os.environ.get("FERMPLOT_CHROMIUM", "/usr/bin/chromium"),
            **{
                key: value
                for key, value in os.environ.items()
                if key.startswith("EXPORT_CHILD_")
            },
        }

    def _render_and_attach(
        self, claim: ExportClaim, manifest: PublicationManifest, workdir: Path
    ) -> str:
        manifest_path = workdir / "manifest.json"
        manifest_path.write_bytes(manifest.model_dump_json().encode())
        manifest_path.chmod(0o600)
        output = workdir / f"output.{claim.format}"
        stderr = (workdir / "render.stderr").open("w")
        process = subprocess.Popen(
            [
                *self._render_command,
                "--manifest",
                str(manifest_path),
                "--format",
                claim.format,
                "--out",
                str(output),
                "--manifest-hash",
                claim.manifest_hash,
                "--work",
                str(workdir),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=stderr,
            text=True,
            bufsize=1,
            cwd=workdir,
            env=self._child_environment(workdir),
            start_new_session=True,
            preexec_fn=self._confine,
        )
        report: dict | None = None
        refusal: str | None = None
        handle = ChildHandle.open(process.pid)
        try:
            if handle is None:
                refusal = "child_start_failed"
            else:
                report, refusal = self._gate_and_monitor(process, handle, claim)
        finally:
            exited = self._terminate_tree(process, handle)
            if handle is not None:
                handle.close()
            stderr.close()
        if not exited:
            refusal = "render_tree_survived"
        code = self._outcome(claim, manifest, output, report, refusal, process.returncode)
        self._finalize(claim, code, exit_confirmed=exited)
        return code

    def _outcome(
        self,
        claim: ExportClaim,
        manifest: PublicationManifest,
        output: Path,
        report: dict | None,
        refusal: str | None,
        returncode: int | None,
    ) -> str:
        if refusal is not None:
            return refusal
        if report is None:
            return "render_crashed" if returncode not in (0, None) else "render_failed"
        if report.get("outcome") != RENDERED:
            code = str(report.get("code", "render_failed"))
            return code if code in PERMANENT_RENDER_CODES else "render_failed"
        if returncode != 0:
            return "render_crashed"
        try:
            content = output.read_bytes()
        except OSError:
            return "render_failed"
        if len(content) > REPORT_EXPORT_FILE_MAX_BYTES or not content:
            return "output_too_large" if content else "render_failed"
        sha256 = hashlib.sha256(content).hexdigest()
        digests = {
            **self._build_digests,
            "payloads": canonical_digest([item.payload_hash for item in manifest.items]),
            "profile": claim.renderer_profile,
            "image": claim.renderer_build,
            "echarts": str(report.get("echarts", "")),
            "browser": str(report.get("browser") or "none"),
            "node": str(report.get("node", "")),
        }
        try:
            with Session(self._engine) as db:
                attach_output(
                    db, claim, manifest=manifest, content=content, sha256=sha256, digests=digests
                )
        except AttemptRefused as refused:
            return refused.code
        except DBAPIError as exc:
            return "busy_contention" if is_bounded_wait_error(exc) else "internal_error"
        return RENDERED

    def _gate_and_monitor(
        self, process: subprocess.Popen, handle: ChildHandle, claim: ExportClaim
    ) -> tuple[dict | None, str | None]:
        with Session(self._engine) as db:
            recorded = record_child_identity(
                db, claim, child_pid=handle.pid, child_start_ticks=handle.start_ticks
            )
        if not recorded:
            return None, "lease_expired"
        process.stdin.write("GO\n")
        process.stdin.flush()
        return self._monitor(process, handle, claim)

    def _monitor(
        self, process: subprocess.Popen, handle: ChildHandle, claim: ExportClaim
    ) -> tuple[dict | None, str | None]:
        now = datetime.now(timezone.utc)
        deadline = monotonic() + max((claim.wall_deadline_at - now).total_seconds(), 0)
        next_heartbeat = monotonic() + self.heartbeat_seconds
        report: dict | None = None
        buffer = bytearray()
        while True:
            timeout = max(0.0, min(deadline, next_heartbeat) - monotonic())
            readable, _, _ = select.select([process.stdout, handle.fd], [], [], min(timeout, 0.5))
            if process.stdout in readable:
                buffer.extend(os.read(process.stdout.fileno(), 4096))
                if len(buffer) > 16_384:
                    return None, "render_failed"
                while b"\n" in buffer:
                    line, _, remainder = buffer.partition(b"\n")
                    buffer = bytearray(remainder)
                    if line.startswith(b"{"):
                        report = json.loads(line)
            if handle.fd in readable or process.poll() is not None:
                return report, None
            if self.stopping.is_set():
                return None, "worker_stopped"
            moment = monotonic()
            if moment >= deadline:
                return None, "deadline_exceeded"
            if moment >= next_heartbeat:
                with Session(self._engine) as db:
                    renewed = heartbeat_attempt(db, claim, lease_seconds=self._lease_seconds)
                    reason = None if renewed else attempt_refused(db, claim)
                if not renewed:
                    return None, reason or "lease_expired"
                next_heartbeat = moment + self.heartbeat_seconds

    def _terminate_tree(self, process: subprocess.Popen, handle: ChildHandle | None) -> bool:
        """End the child's whole session and return whether it is proven empty."""
        session_id = process.pid
        self._signal_session(session_id, signal.SIGTERM)
        if handle is not None and process.poll() is None:
            handle.terminate(
                grace_seconds=TERMINATE_GRACE_SECONDS, kill_wait_seconds=KILL_WAIT_SECONDS
            )
        try:
            process.wait(timeout=KILL_WAIT_SECONDS)
        except subprocess.TimeoutExpired:
            logger.error("Render child %s did not exit", process.pid)
            return False
        deadline = monotonic() + TREE_WAIT_SECONDS
        escalated = False
        while True:
            survivors = session_members(session_id)
            if not survivors:
                return True
            if monotonic() > deadline:
                logger.error("Render tree of %s left %d processes", process.pid, len(survivors))
                return False
            self._signal_session(session_id, signal.SIGKILL if escalated else signal.SIGTERM)
            escalated = True
            select.select([], [], [], 0.2)

    @staticmethod
    def _signal_session(session_id: int, signum: int) -> None:
        for pid, start_ticks in session_members(session_id):
            member = ChildHandle.open(pid, start_ticks)
            if member is None:
                continue
            try:
                member.send(signum)
            finally:
                member.close()

    def _finalize(self, claim: ExportClaim, code: str, *, exit_confirmed: bool) -> None:
        with Session(self._engine) as db:
            state = finalize_attempt(
                db,
                request_id=claim.request_id,
                attempt_id=claim.attempt_id,
                token=claim.token,
                code=code,
                exit_confirmed=exit_confirmed,
            )
            db.commit()
        if state is None:
            logger.warning("Attempt %s was already finalized by another owner", claim.attempt_id)
