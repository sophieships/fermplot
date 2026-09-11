"""Read child handshakes and confirm process exit through an owned pidfd."""

import logging
import select
import subprocess

from app.workers.process_identity import ChildHandle

logger = logging.getLogger(__name__)


def read_child_line(
    process: subprocess.Popen, handle: ChildHandle, timeout: float
) -> str | None:
    """Read a text handshake when output arrives before the child exits or time expires."""
    readable, _, _ = select.select([process.stdout, handle.fd], [], [], timeout)
    if process.stdout in readable:
        line = process.stdout.readline()
        return line if line else None
    return None


def ensure_child_exit(
    process: subprocess.Popen,
    handle: ChildHandle | None,
    *,
    grace_seconds: float,
    kill_wait_seconds: float,
) -> bool:
    """Terminate an identified child and report whether its process exit is confirmed."""
    if process.poll() is None and handle is not None:
        handle.terminate(grace_seconds=grace_seconds, kill_wait_seconds=kill_wait_seconds)
    try:
        process.wait(timeout=kill_wait_seconds)
    except subprocess.TimeoutExpired:
        logger.error("Child %s did not exit; its slot stays occupied", process.pid)
        return False
    return True
