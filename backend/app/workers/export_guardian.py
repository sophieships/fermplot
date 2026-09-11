"""Independent cleanup of an export session when its database coordinator disappears.

The guardian owns the private directory and survives coordinator SIGKILL. It receives
the render identity before GO and watches a pidfd opened by the coordinator before
launch. Closing the control pipe after normal attachment also triggers cleanup.
"""

from __future__ import annotations

import os
import select
import shutil
import signal
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from time import monotonic

from app.workers.child_process import FramedReader
from app.workers.process_identity import ChildHandle

CLEANUP_SECONDS = 15.0
REPLY_SECONDS = 5.0
DIRECTORY_REPLY_BYTES = 4096
REGISTRATION_REPLY = b"registered"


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



def _end_session(session_id: int) -> None:
    deadline = monotonic() + CLEANUP_SECONDS
    while members := session_members(session_id):
        if monotonic() >= deadline:
            raise RuntimeError(f"Export session {session_id} survived guardian cleanup")
        for pid, ticks in members:
            handle = ChildHandle.open(pid, ticks)
            if handle is not None:
                try:
                    handle.send(signal.SIGKILL)
                finally:
                    handle.close()
        select.select([], [], [], 0.05)


@dataclass
class GuardedDirectory:
    """An attempt directory whose cleanup does not depend on the coordinator surviving."""

    path: Path
    process: subprocess.Popen
    reader: FramedReader
    deadline: float

    def register(self, handle: ChildHandle) -> None:
        """Wait until the guardian owns the render session before permitting GO."""
        self.process.stdin.write(f"{handle.pid} {handle.start_ticks}\n".encode("ascii"))
        self.process.stdin.flush()
        reply, reason = self.reader.read(
            deadline=min(self.deadline, monotonic() + REPLY_SECONDS),
            limit=len(REGISTRATION_REPLY),
        )
        if reason is not None or reply != REGISTRATION_REPLY:
            raise RuntimeError(
                f"Export guardian did not register the render session: {reason or 'invalid_reply'}"
            )


@contextmanager
def guard_attempt(
    temp_root: Path, *, prefix: str, deadline: float
) -> Iterator[GuardedDirectory]:
    """Keep an independent guardian alive through render, attachment and directory cleanup."""
    parent_fd = os.pidfd_open(os.getpid())
    try:
        process = subprocess.Popen(
            [sys.executable, "-m", "app.workers.export_guardian",
             str(parent_fd), str(temp_root), prefix],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            bufsize=0,
            pass_fds=(parent_fd,),
            start_new_session=True,
            cwd=Path(__file__).resolve().parents[2],
            env={"PATH": os.environ["PATH"]},
        )
    finally:
        os.close(parent_fd)
    try:
        reader = FramedReader(process.stdout.fileno())
        directory, reason = reader.read(
            deadline=min(deadline, monotonic() + REPLY_SECONDS), limit=DIRECTORY_REPLY_BYTES
        )
        directory = (directory or b"").strip()
        if reason is not None or not directory:
            raise RuntimeError(
                f"Export guardian did not create its private directory: {reason or 'invalid_reply'}"
            )
        yield GuardedDirectory(Path(os.fsdecode(directory)), process, reader, deadline)
    finally:
        process.stdin.close()
        # A refused oversized reply can block the guardian's writer; closing the
        # read end lets its existing finally clean the session and directory.
        process.stdout.close()
        returncode = process.wait(timeout=CLEANUP_SECONDS + 5)
        if returncode != 0:
            raise RuntimeError(f"Export guardian cleanup failed with exit {returncode}")


def main() -> None:
    """Own one directory until the coordinator exits or closes its control pipe."""
    parent_fd = int(sys.argv[1])
    directory = Path(tempfile.mkdtemp(dir=sys.argv[2], prefix=sys.argv[3]))
    session_id: int | None = None
    buffered = b""
    try:
        print(directory, flush=True)
        while True:
            ready, _, _ = select.select([sys.stdin, parent_fd], [], [])
            if sys.stdin in ready:
                chunk = os.read(sys.stdin.fileno(), 128)
                if not chunk:
                    break
                buffered += chunk
                if b"\n" in buffered:
                    pid, ticks = map(int, buffered.strip().split())
                    session_id = pid
                    handle = ChildHandle.open(pid, ticks)
                    if handle is None:
                        raise RuntimeError("Export child disappeared before guardian registration")
                    handle.close()
                    buffered = b""
                    print("registered", flush=True)
            if parent_fd in ready:
                break
    finally:
        if session_id is not None:
            _end_session(session_id)
        shutil.rmtree(directory)
        os.close(parent_fd)


if __name__ == "__main__":
    main()
