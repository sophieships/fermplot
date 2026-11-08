"""Scripted child for the containment suite: the real handshake and timer, scripted work.

``CONTAINMENT_CHILD_MODE`` selects the behaviour after GO. Every mode uses the real
attempt guard, control engine and backend registration so the supervisor and watchdog
are exercised exactly as production would drive them.
"""

import os
import resource
import sys
import time
from pathlib import Path
from time import monotonic

from sqlalchemy import text

from app.workers import response_child
from app.workers.response_control import (
    AttemptRefused,
    ResponseAttemptGuard,
    control_engine,
)


_CAP_NOT_APPLIED = {
    "outcome": "failed", "code": "internal_error", "transient": False,
    "detail": {"cap": "not_applied"},
}


def scripted(claimed, *, database_url, storage_root, max_retained_bytes, stop, **_deadline):
    """Run the selected containment scenario and report like the production child."""
    mode = os.environ["CONTAINMENT_CHILD_MODE"]
    control = control_engine(database_url, f"fermplot-response-control:{claimed.attempt_id}")
    science = control_engine(database_url, f"fermplot-response:{claimed.attempt_id}")
    guard = ResponseAttemptGuard(control, claimed, stop=stop, wall_deadline_monotonic=monotonic() + 3600)
    try:
        if mode == "long_sql":
            with science.connect() as connection:
                connection.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
                connection.execute(text("SET LOCAL statement_timeout = '60s'"))
                guard.register_backend(connection)
                connection.execute(text("SELECT pg_sleep(600)"))
            guard.clear_backend()
            return {"outcome": "failed", "code": "internal_error", "transient": False}
        with science.connect() as connection:
            guard.register_backend(connection)
            connection.execute(text("SELECT 1"))
        guard.clear_backend()
        if ready_path := os.environ.get("CONTAINMENT_EXTRACTION_READY_PATH"):
            Path(ready_path).touch()
        if mode == "allocate_beyond_cap":
            limit = resource.getrlimit(resource.RLIMIT_AS)[0]
            if limit == resource.RLIM_INFINITY:
                return _CAP_NOT_APPLIED
            # Bounded so an unapplied cap reports itself instead of exhausting the host;
            # an applied one raises MemoryError, which ends the child exactly as an
            # uncaught failure in production work would.
            blocks, allocated, block = [], 0, 64 * 1024**2
            while allocated < limit * 2:
                blocks.append(bytearray(block))
                allocated += block
            return _CAP_NOT_APPLIED
        if mode == "spin_cooperative":
            while True:
                guard.check_active()
                sum(range(10_000))
        if mode == "spin_uncooperative":
            while True:
                sum(range(10_000))
        raise RuntimeError(f"unknown containment mode {mode}")
    except AttemptRefused as exc:
        return {"outcome": "failed", "code": exc.code, "transient": False}
    finally:
        science.dispose()
        control.dispose()


def main() -> int:
    """Delay the identity report when asked, then run the real handshake."""
    delay = float(os.environ.get("CONTAINMENT_IDENTITY_DELAY_SECONDS", "0"))
    if delay:
        time.sleep(delay)
    return response_child.main(run=scripted)


if __name__ == "__main__":
    sys.exit(main())
