"""The address-space cap a contained child sets on itself before it reports its identity."""

from __future__ import annotations

import resource
from pathlib import Path

PROC_STATUS = Path("/proc/self/status")


def mapped_bytes() -> int:
    """Return this process's ``VmSize`` in bytes, or 0 where there is no ``/proc``."""
    try:
        status = PROC_STATUS.read_text()
    except FileNotFoundError:
        return 0
    for line in status.splitlines():
        if line.startswith("VmSize:"):
            return int(line.split()[1]) * 1024
    return 0


def cap_address_space(work_bytes: int) -> None:
    """Cap ``RLIMIT_AS`` at what the process has already mapped plus ``work_bytes``.

    Where ``mapped_bytes`` reads 0 the budget alone becomes the cap.
    """
    cap = mapped_bytes() + work_bytes
    resource.setrlimit(resource.RLIMIT_AS, (cap, cap))
