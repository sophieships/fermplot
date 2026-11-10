"""A shared wall-clock budget for statements and commit in one database transaction."""

from contextlib import contextmanager
from time import monotonic
from collections.abc import Iterator

from sqlalchemy import Connection, event
from sqlalchemy.sql.expression import RollbackToSavepointClause


class TransactionBudgetExceeded(Exception):
    """The transaction exhausted its wall-clock allowance before publication."""


@contextmanager
def transaction_budget(
    connection: Connection,
    *,
    timeout_ms: int,
    lock_timeout_ms: int,
    statement_timeout_ms: int | None = None,
    max_overrun_ms: int = 0,
) -> Iterator[float]:
    """Limit each database call to the remaining transaction allowance.

    Yields the ``monotonic()`` deadline that the statement and commit checks use.

    The server limits go out when the transaction starts, and again once the statement
    limit last sent would let a statement end more than ``max_overrun_ms`` after the
    deadline. At zero no statement outlasts the deadline, at one settings round trip
    for each statement that starts later than the last one sent.

    The deadline is checked locally at statement and commit boundaries, not during Python
    processing or implicit server-cursor fetches. A streaming caller must check its
    remaining budget between chunks. The caller owns rollback on failure. Checkout precedes the
    budget; network failure and rollback cleanup are not bounded by PostgreSQL timeouts.
    """
    if (
        timeout_ms <= 0
        or lock_timeout_ms <= 0
        or (statement_timeout_ms is not None and statement_timeout_ms <= 0)
    ):
        raise ValueError("Transaction timeouts must be positive")
    deadline = monotonic() + timeout_ms / 1000
    sent_statement_limit: int | None = None

    def forget(*_) -> None:
        nonlocal sent_statement_limit
        sent_statement_limit = None

    def configure(conn) -> None:
        nonlocal sent_statement_limit
        remaining = int((deadline - monotonic()) * 1000)
        if remaining <= 0:
            raise TransactionBudgetExceeded()
        if sent_statement_limit is not None and sent_statement_limit - remaining <= max_overrun_ms:
            return
        statement_limit = (
            min(statement_timeout_ms, remaining) if statement_timeout_ms is not None else remaining
        )
        # Server-side cursors cannot execute settings as their declared query.
        with conn.connection.cursor() as cursor:
            cursor.execute(
                f"SELECT set_config('statement_timeout', '{statement_limit}', true),"
                f" set_config('lock_timeout', '{min(lock_timeout_ms, remaining)}', true)"
            )
        sent_statement_limit = statement_limit

    def bound_statement(conn, cursor, statement, parameters, context, executemany):
        # Settings cannot precede recovery from an aborted savepoint: they hide the
        # original SQLSTATE and prevent the rollback that the transaction needs.
        if context.compiled is not None and isinstance(
            context.compiled.statement, RollbackToSavepointClause
        ):
            # The rollback reverts any setting sent since the savepoint.
            forget()
            return
        configure(conn)

    def bound_commit(conn):
        try:
            configure(conn)
        except TransactionBudgetExceeded:
            # SQLAlchemy deactivates a failed commit before pool reset, so its
            # later rollback cannot close this still-open DBAPI transaction.
            conn.connection.rollback()
            raise
        finally:
            forget()

    event.listen(connection, "before_cursor_execute", bound_statement)
    event.listen(connection, "commit", bound_commit)
    event.listen(connection, "rollback", forget)
    try:
        yield deadline
    finally:
        event.remove(connection, "before_cursor_execute", bound_statement)
        event.remove(connection, "commit", bound_commit)
        event.remove(connection, "rollback", forget)
