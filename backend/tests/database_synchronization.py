"""Observe PostgreSQL lock contention before releasing a test's blocking transaction."""

from time import monotonic, sleep

from sqlalchemy import text
from sqlalchemy.orm import Session


def wait_for_blocked_session(
    blocker: Session, *, minimum_waiters: int = 1, timeout: float = 10.0
) -> None:
    """Wait until the requested number of backends are blocked by this transaction."""
    deadline = monotonic() + timeout
    while blocker.scalar(text(
        "SELECT count(DISTINCT pid) FROM pg_locks"
        " WHERE NOT granted AND pg_backend_pid() = ANY(pg_blocking_pids(pid))"
    )) < minimum_waiters:
        assert monotonic() < deadline, f"fewer than {minimum_waiters} sessions waited on the blocking transaction"
        sleep(0.01)
