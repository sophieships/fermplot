"""Observe PostgreSQL lock contention, its clock and the statements a test sends."""

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime
from time import monotonic, sleep

from sqlalchemy import TextClause, event, text
from sqlalchemy.orm import Session


def await_database_clock(db: Session, moment: datetime) -> None:
    """Return once the database clock has passed `moment`."""
    deadline = monotonic() + 30.0
    while not db.scalar(text("SELECT clock_timestamp() > :moment"), {"moment": moment}):
        if monotonic() > deadline:
            raise AssertionError("the database clock never reached the lapsed lease")
        sleep(0.005)


def wait_for_blocked_session(
    blocker: Session,
    *,
    minimum_waiters: int = 1,
    timeout: float = 10.0,
    completed: Callable[[], bool] | None = None,
) -> None:
    """Wait for backends blocked by this transaction or for the operation to complete."""
    _wait_for_waiters(
        blocker,
        text(
            "SELECT count(DISTINCT pid) FROM pg_locks"
            " WHERE NOT granted AND pg_backend_pid() = ANY(pg_blocking_pids(pid))"
        ),
        {},
        minimum_waiters=minimum_waiters,
        timeout=timeout,
        failure=f"fewer than {minimum_waiters} sessions waited on the blocking transaction",
        completed=completed,
    )


def wait_for_lock_waiters(
    observer: Session, *, minimum_waiters: int, timeout: float = 10.0
) -> None:
    """Wait until the requested number of backends in this database wait on any lock."""
    _wait_for_waiters(
        observer,
        text(
            "SELECT count(DISTINCT pid) FROM pg_locks WHERE NOT granted AND pid IN"
            " (SELECT pid FROM pg_locks WHERE database ="
            " (SELECT oid FROM pg_database WHERE datname = current_database()))"
        ),
        {},
        minimum_waiters=minimum_waiters,
        timeout=timeout,
        failure=f"fewer than {minimum_waiters} sessions waited on a lock",
    )


def wait_for_advisory_lock_waiter(
    observer: Session, lock_key: int, *, timeout: float = 10.0
) -> None:
    """Wait until a backend in this database waits for the session advisory lock ``lock_key``."""
    # PostgreSQL reports a bigint advisory key as its high and low 32-bit halves.
    _wait_for_waiters(
        observer,
        text(
            "SELECT count(DISTINCT pid) FROM pg_locks"
            " WHERE locktype = 'advisory' AND NOT granted AND objsubid = 1"
            " AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
            " AND classid::bigint = :classid AND objid::bigint = :objid"
        ),
        {"classid": (lock_key >> 32) & 0xFFFFFFFF, "objid": lock_key & 0xFFFFFFFF},
        minimum_waiters=1,
        timeout=timeout,
        failure=f"no session waited on advisory lock {lock_key}",
    )


def _wait_for_waiters(
    session: Session,
    query: TextClause,
    params: Mapping[str, int],
    *,
    minimum_waiters: int,
    timeout: float,
    failure: str,
    completed: Callable[[], bool] | None = None,
) -> None:
    deadline = monotonic() + timeout
    while session.scalar(query, params) < minimum_waiters:
        if completed is not None and completed():
            return
        assert monotonic() < deadline, failure
        sleep(0.01)


@contextmanager
def _count_statements(engine) -> Iterator[list[str]]:
    """Collect the SQL each cursor on `engine` executes while the block runs."""
    statements: list[str] = []

    def record(_connection, _cursor, statement, _parameters, _context, _executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", record)
