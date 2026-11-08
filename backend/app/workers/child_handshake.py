"""The handshake a response or materialization child runs with its supervisor before work."""

from __future__ import annotations

import math
import os
import signal
import sys
import threading
from datetime import datetime, timezone

from app.workers.address_space import cap_address_space
from app.workers.process_identity import process_start_ticks


def await_go(wall_deadline_at: datetime, work_address_space_bytes: int) -> threading.Event | None:
    """Cap the child, arm its deadline, report its identity and wait for ``GO``.

    Returns the event SIGTERM sets, or None when the deadline has already passed or the
    supervisor sent anything but ``GO``.
    """
    remaining = (wall_deadline_at - datetime.now(timezone.utc)).total_seconds()
    if remaining <= 0:
        return None
    # The cap is applied here, not inside the work, so scripted work cannot run without it.
    cap_address_space(work_address_space_bytes)
    # SIGALRM keeps its default disposition, so this timer ends the process even when
    # both control processes are gone; nothing here ever calls alarm() again.
    signal.alarm(max(1, math.ceil(remaining)))
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    pid = os.getpid()
    sys.stdout.write(f'{{"pid": {pid}, "start_ticks": {process_start_ticks(pid)}}}\n')
    sys.stdout.flush()
    if sys.stdin.readline().strip() != "GO":
        return None
    return stop
