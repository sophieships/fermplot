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
) -> Iterator[float]:
    """Limit each database call to the remaining transaction allowance.

    Yields the ``monotonic()`` deadline that the statement and commit checks use.

    The deadline is checked at statement and commit boundaries, not during Python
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

    def configure(cursor):
        remaining = int((deadline - monotonic()) * 1000)
        if remaining <= 0:
            raise TransactionBudgetExceeded()
        statement_limit = (
            min(statement_timeout_ms, remaining) if statement_timeout_ms is not None else remaining
        )
        cursor.execute(f"SET LOCAL statement_timeout = {statement_limit}")
        cursor.execute(f"SET LOCAL lock_timeout = {min(lock_timeout_ms, remaining)}")

    def bound_statement(conn, cursor, statement, parameters, context, executemany):
        # SET LOCAL cannot precede recovery from an aborted savepoint: it hides the
        # original SQLSTATE and prevents the rollback that the transaction needs.
        if context.compiled is not None and isinstance(
            context.compiled.statement, RollbackToSavepointClause
        ):
            return
        # Server-side cursors cannot execute SET LOCAL as their declared query.
        with conn.connection.cursor() as settings_cursor:
            configure(settings_cursor)

    def bound_commit(conn):
        try:
            with conn.connection.cursor() as cursor:
                configure(cursor)
        except TransactionBudgetExceeded:
            # SQLAlchemy deactivates a failed commit before pool reset, so its
            # later rollback cannot close this still-open DBAPI transaction.
            conn.connection.rollback()
            raise

    event.listen(connection, "before_cursor_execute", bound_statement)
    event.listen(connection, "commit", bound_commit)
    try:
        yield deadline
    finally:
        event.remove(connection, "before_cursor_execute", bound_statement)
        event.remove(connection, "commit", bound_commit)
