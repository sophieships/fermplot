"""Read child handshakes and confirm process exit through an owned pidfd."""

import logging
import os
import select
import subprocess
from collections.abc import Callable
from time import monotonic

from app.workers.process_identity import ChildHandle

logger = logging.getLogger(__name__)


class FramedReader:
    """Own a binary pipe's bounded newline framing across consecutive protocol messages.

    Limits exclude LF. Coalesced bytes remain for the next read; callers that finish
    their protocol after one frame discard subsequent bytes with the reader. An empty
    EOF or exited child returns no frame, and an incomplete EOF is refused. Due control
    checks and the absolute deadline take precedence over a complete buffered frame.
    """

    def __init__(self, output_fd: int, *, chunk_bytes: int = 64 * 1024) -> None:
        self._output_fd = output_fd
        self._chunk_bytes = chunk_bytes
        self._buffer = bytearray()

    def read(
        self,
        *,
        deadline: float,
        limit: int,
        exit_fd: int | None = None,
        poll: Callable[[], str | None] | None = None,
        poll_interval: float = 0.2,
    ) -> tuple[bytes | None, str | None]:
        """Return one frame or a framing/control refusal before the absolute deadline."""
        next_poll = monotonic()
        while True:
            moment = monotonic()
            if moment >= deadline:
                return None, "frame_deadline_exceeded"
            if moment >= next_poll:
                reason = poll() if poll is not None else None
                next_poll = monotonic() + poll_interval
                if monotonic() >= deadline:
                    return None, "frame_deadline_exceeded"
                if reason is not None:
                    return None, reason
            index = self._buffer.find(b"\n")
            if index > limit or (index < 0 and len(self._buffer) > limit):
                return None, "frame_too_large"
            if index >= 0:
                frame = bytes(self._buffer[:index])
                del self._buffer[:index + 1]
                return frame, None
            wait = max(0.0, min(deadline, next_poll) - monotonic())
            descriptors = [self._output_fd]
            if exit_fd is not None:
                descriptors.append(exit_fd)
            readable, _, _ = select.select(descriptors, [], [], wait)
            if self._output_fd in readable:
                # One sentinel byte distinguishes a full-sized frame from an overflow.
                chunk = os.read(
                    self._output_fd, min(self._chunk_bytes, limit + 1 - len(self._buffer))
                )
                if not chunk:
                    return None, "frame_incomplete" if self._buffer else None
                self._buffer.extend(chunk)
            elif exit_fd is not None and exit_fd in readable:
                return None, "frame_incomplete" if self._buffer else None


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
