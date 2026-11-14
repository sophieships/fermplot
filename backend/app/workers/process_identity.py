"""Linux process identity recorded on each claimed attempt.

A process is named by its PID together with the kernel start ticks from
``/proc/<pid>/stat``, inside a host named by the kernel boot identity and the PID
namespace inode.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

BOOT_ID_PATH = Path("/proc/sys/kernel/random/boot_id")
PID_NAMESPACE_PATH = Path("/proc/self/ns/pid")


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


def local_identity() -> tuple[HostIdentity, int]:
    """Return this process's host identity, under a fresh service instance, and start ticks.

    Without procfs (macOS development) the boot id, PID namespace and start ticks are
    constants that satisfy the attempt checks.
    """
    boot = host_boot_id() if BOOT_ID_PATH.exists() else UUID(int=0)
    inode = pid_namespace_inode() if PID_NAMESPACE_PATH.exists() else 1
    return HostIdentity(boot, inode, uuid4()), process_start_ticks(os.getpid()) or 0
