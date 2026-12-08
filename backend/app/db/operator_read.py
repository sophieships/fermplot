"""Read-only PostgreSQL connections with the operator statement and lock bounds."""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager

import psycopg
from psycopg.errors import LockNotAvailable, QueryCanceled

from app.db.client_dsn import OperatorDatabaseError

STATEMENT_TIMEOUT_MS = 15_000
LOCK_TIMEOUT_MS = 5_000


@contextmanager
def bounded_read_cursor(
    dsn: str, *, statement_timeout_ms: int = STATEMENT_TIMEOUT_MS
) -> Generator[psycopg.Cursor]:
    """Yield a cursor in a read-only transaction whose statements and lock waits are bounded.

    Raises:
        OperatorDatabaseError: A statement exceeded ``statement_timeout`` or a lock
            wait exceeded ``lock_timeout``.
    """
    lock_timeout_ms = LOCK_TIMEOUT_MS
    try:
        with psycopg.connect(dsn) as connection:
            connection.read_only = True
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT set_config('statement_timeout', %s, true),"
                    " set_config('lock_timeout', %s, true),"
                    " set_config('TimeZone', 'UTC', true)",
                    (str(statement_timeout_ms), str(lock_timeout_ms)),
                )
                yield cursor
    except LockNotAvailable as exc:
        raise OperatorDatabaseError(
            f"read waited longer than lock_timeout {lock_timeout_ms} ms"
        ) from exc
    except QueryCanceled as exc:
        raise OperatorDatabaseError(
            f"read ran longer than statement_timeout {statement_timeout_ms} ms"
        ) from exc
