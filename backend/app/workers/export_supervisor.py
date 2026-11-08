"""Run one report export at a time in a confined render process tree.

The coordinator alone holds database access. The render child starts in its own session,
user namespace and empty network namespace with a private data-segment and file-size
ceiling, waits for GO until its identity is recorded, and is monitored through a pidfd
against the attempt lease and the original wall deadline. When it ends for any reason,
every process still in its session is terminated and proven gone before the attempt is
finalized. An independent guardian watches the coordinator pidfd, ends the same tree
on coordinator loss, and owns cleanup of its private work directory.
"""

from __future__ import annotations

import ctypes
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
from pathlib import Path
from time import monotonic

from sqlalchemy import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.attempt_policies import FAMILY_POLICIES
from app.models.domain import REPORT_EXPORT_FILE_MAX_BYTES
from app.schemas.report_publication import PublicationManifest
from app.core.digests import ARTIFACT_V1, canonical_digest, sha256_hex
from app.kernel.database_waits import is_bounded_wait_error
from app.workers.child_process import FramedReader
from app.workers.export_control import (
    RENDERED,
    ExportClaim,
    attach_output,
    attempt_refused,
    claim_next_request,
    expire_lost_attempts,
    finalize_attempt,
    heartbeat_attempt,
    load_manifest,
    record_child_identity,
    remaining_wall_seconds,
)
from app.workers.export_guardian import GuardedDirectory, guard_attempt, session_members
from app.workers.process_identity import ChildHandle, HostIdentity, process_start_ticks
from app.workers.response_control import AttemptRefused

logger = logging.getLogger(__name__)
DATA_LIMIT_BYTES = 1024**3
TERMINATE_GRACE_SECONDS = 5.0
KILL_WAIT_SECONDS = 10.0
_FRAMING_REFUSALS = {
    "frame_too_large": "render_failed",
    "frame_deadline_exceeded": "deadline_exceeded",
}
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
    # PR_SET_PDEATHSIG covers the interval before the independent guardian has
    # registered this child. Descendants cannot start until registration and GO.
    if ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, int(signal.SIGKILL)) != 0:
        raise OSError(ctypes.get_errno(), "Cannot bind render child to its parent")


def _parse_report(line: bytes) -> dict | None:
    """Return the renderer's report, or log the refused line with its reason and return None."""
    try:
        report = json.loads(line)
    except (ValueError, RecursionError) as exc:
        reason = f"not JSON ({exc})"
    else:
        if isinstance(report.get("outcome"), str):
            return report
        reason = "no string outcome"
    logger.warning("Renderer line refused, %s: %r", reason, line[:512])
    return None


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
        lease_seconds: int = FAMILY_POLICIES["export"].lease_seconds,
        heartbeat_seconds: float = FAMILY_POLICIES["export"].heartbeat_seconds,
        wall_deadline_seconds: float = FAMILY_POLICIES["export"].wall_deadline_seconds,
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
        self._pid = os.getpid()
        self._start_ticks = process_start_ticks(self._pid)
        if self._start_ticks is None:
            raise RuntimeError("export supervisor process identity is unavailable")

    def _confine(self) -> None:
        confine_render_process(data_limit_bytes=self._data_limit_bytes)
        if os.getppid() != self._pid:
            os.kill(os.getpid(), signal.SIGKILL)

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
                deadline = monotonic() + max(remaining_wall_seconds(db, claim), 0)
        except AttemptRefused as refused:
            self._finalize(claim, refused.code, exit_confirmed=True)
            return
        with guard_attempt(
            self._temp_root, prefix=f"export-{claim.attempt_id}-", deadline=deadline
        ) as guarded:
            code = self._render_and_attach(claim, manifest, guarded)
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
        self, claim: ExportClaim, manifest: PublicationManifest, guarded: GuardedDirectory
    ) -> str:
        workdir = guarded.path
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
                guarded.register(handle)
                report, refusal = self._gate_and_monitor(process, handle, claim, guarded.deadline)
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
        sha256 = sha256_hex(content)
        digests = {
            **self._build_digests,
            "payloads": canonical_digest(
                [item.payload_hash for item in manifest.items], ARTIFACT_V1
            ),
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
        self, process: subprocess.Popen, handle: ChildHandle, claim: ExportClaim, deadline: float
    ) -> tuple[dict | None, str | None]:
        with Session(self._engine) as db:
            recorded = record_child_identity(
                db, claim, child_pid=handle.pid, child_start_ticks=handle.start_ticks
            )
            if not recorded:
                return None, attempt_refused(db, claim) or "lease_expired"
        process.stdin.write("GO\n")
        process.stdin.flush()
        return self._monitor(process, handle, claim, deadline)

    def _monitor(
        self,
        process: subprocess.Popen,
        handle: ChildHandle,
        claim: ExportClaim,
        deadline: float,
    ) -> tuple[dict | None, str | None]:
        next_heartbeat = monotonic() + self.heartbeat_seconds

        def control() -> str | None:
            nonlocal next_heartbeat
            if self.stopping.is_set():
                return "worker_stopped"
            moment = monotonic()
            if moment < next_heartbeat:
                return None
            with Session(self._engine) as db:
                renewed = heartbeat_attempt(db, claim, lease_seconds=self._lease_seconds)
                reason = None if renewed else attempt_refused(db, claim)
            if not renewed:
                return reason or "lease_expired"
            next_heartbeat = moment + self.heartbeat_seconds
            return None

        report: dict | None = None
        reader = FramedReader(process.stdout.fileno(), chunk_bytes=4096)
        while True:
            line, refusal = reader.read(
                deadline=deadline,
                limit=16_384 - 1,  # 16 KiB including the LF
                exit_fd=handle.fd,
                poll=control,
                poll_interval=min(self.heartbeat_seconds, 0.5),
            )
            if line is not None:
                if line.startswith(b"{"):
                    report = _parse_report(line)
                    if report is None:
                        return None, "render_failed"
            elif refusal in (None, "frame_incomplete"):
                if process.poll() is not None:
                    return report, None
            else:
                return None, _FRAMING_REFUSALS.get(refusal, refusal)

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
