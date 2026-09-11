"""Observe PostgreSQL lock contention before releasing a test's blocking transaction."""

from time import monotonic, sleep

from sqlalchemy import text
from sqlalchemy.orm import Session


def wait_for_blocked_session(blocker: Session, *, timeout: float = 10.0) -> None:
    """Wait until another backend is blocked by this session's current transaction."""
    deadline = monotonic() + timeout
    while not blocker.scalar(text(
        "SELECT EXISTS (SELECT 1 FROM pg_locks"
        " WHERE NOT granted AND pg_backend_pid() = ANY(pg_blocking_pids(pid)))"
    )):
        assert monotonic() < deadline, "no session waited on the blocking transaction"
        sleep(0.01)
