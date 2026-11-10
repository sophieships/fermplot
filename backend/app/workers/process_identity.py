"""Durable Linux process identity for contained scientific children.

A PID alone is recyclable. A child is identified by its PID together with the kernel
start ticks from ``/proc/<pid>/stat``, inside a host named by the kernel boot identity
and the PID namespace inode. Signals travel only through a pidfd opened on the real
process, so a recycled PID can never receive a signal meant for the original.
"""

from __future__ import annotations

import os
import select
import signal
import sys
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

BOOT_ID_PATH = Path("/proc/sys/kernel/random/boot_id")
PID_NAMESPACE_PATH = Path("/proc/self/ns/pid")


class ProcessContainmentUnavailable(RuntimeError):
    """This host cannot prove child identity; the response runtime must not start."""


def require_linux_pidfd() -> None:
    """Refuse to run without pidfd, pidfd signalling and procfs identity sources.

    Raises:
        ProcessContainmentUnavailable: On any non-Linux host or a kernel without pidfd.
    """
    missing = [
        name
        for name, present in (
            ("linux", sys.platform.startswith("linux")),
            ("os.pidfd_open", hasattr(os, "pidfd_open")),
            ("signal.pidfd_send_signal", hasattr(signal, "pidfd_send_signal")),
            ("boot_id", BOOT_ID_PATH.exists()),
            ("pid namespace", PID_NAMESPACE_PATH.exists()),
        )
        if not present
    ]
    if missing:
        raise ProcessContainmentUnavailable(
            "response containment requires Linux pidfd support; missing: " + ", ".join(missing)
        )


def host_boot_id() -> UUID:
    """Return the kernel boot identity of this host."""
    return UUID(BOOT_ID_PATH.read_text().strip())


def pid_namespace_inode() -> int:
    """Return the inode identifying this process's PID namespace."""
    return os.stat(PID_NAMESPACE_PATH).st_ino


def parse_start_ticks(stat: str) -> int:
    """Return the starttime field of one ``/proc/<pid>/stat`` line."""
    # The command name is parenthesised and may contain spaces; starttime is field 22.
    fields = stat[stat.rindex(")") + 2 :].split()
    return int(fields[19])


def process_start_ticks(pid: int) -> int | None:
    """Return the kernel start ticks of ``pid``, or None when no such process exists."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except (FileNotFoundError, ProcessLookupError):
        return None
    return parse_start_ticks(stat)


@dataclass(frozen=True)
class HostIdentity:
    """Where an attempt runs: boot, PID namespace and the service instance."""

    boot_id: UUID
    pid_namespace_inode: int
    service_instance_id: UUID

    @classmethod
    def local(cls, service_instance_id: UUID) -> HostIdentity:
        """Read this host's identity."""
        return cls(host_boot_id(), pid_namespace_inode(), service_instance_id)


class ChildHandle:
    """A pidfd on one verified process; signals cannot reach a recycled PID."""

    def __init__(self, pid: int, start_ticks: int, fd: int) -> None:
        self.pid = pid
        self.start_ticks = start_ticks
        self.fd = fd

    @classmethod
    def open(cls, pid: int, expected_start_ticks: int | None = None) -> ChildHandle | None:
        """Open a pidfd on ``pid`` and verify its start ticks.

        Returns None when the process is gone or is a different process with the same
        PID, which are both proofs that the expected process has exited.
        """
        try:
            fd = os.pidfd_open(pid)
        except ProcessLookupError:
            return None
        ticks = process_start_ticks(pid)
        if ticks is None or (expected_start_ticks is not None and ticks != expected_start_ticks):
            os.close(fd)
            return None
        return cls(pid, ticks, fd)

    def send(self, signum: int) -> None:
        """Signal the process through its pidfd."""
        try:
            signal.pidfd_send_signal(self.fd, signum)
        except ProcessLookupError:
            return

    def wait_exit(self, timeout: float) -> bool:
        """Wait for exit; a pidfd becomes readable once its process has terminated."""
        readable, _, _ = select.select([self.fd], [], [], timeout)
        return bool(readable)

    def terminate(self, *, grace_seconds: float, kill_wait_seconds: float) -> bool:
        """Send SIGTERM, escalate to SIGKILL after ``grace_seconds`` and confirm exit."""
        self.send(signal.SIGTERM)
        if self.wait_exit(grace_seconds):
            return True
        self.send(signal.SIGKILL)
        return self.wait_exit(kill_wait_seconds)

    def close(self) -> None:
        """Release the pidfd."""
        os.close(self.fd)


def local_identity() -> tuple[HostIdentity, int]:
    """Return this process's host identity, under a fresh service instance, and start ticks.

    Without procfs (macOS development) the boot id, PID namespace and start ticks are
    constants that satisfy the attempt checks.
    """
    boot = host_boot_id() if BOOT_ID_PATH.exists() else UUID(int=0)
    inode = pid_namespace_inode() if PID_NAMESPACE_PATH.exists() else 1
    return HostIdentity(boot, inode, uuid4()), process_start_ticks(os.getpid()) or 0
