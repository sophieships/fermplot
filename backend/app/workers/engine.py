"""Database engine for the ingestion worker role."""

from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine

from app.db.database import (
    DATABASE_URL,
    POOL_MAX_OVERFLOW,
    POOL_SIZE,
    POOL_TIMEOUT,
)

WORKER_APPLICATION_NAME = "fermplot-ingestion-worker"

# The longest real ingestion statement is a bulk insert well under half an hour, and
# a hung one holds its locks until the connection is cut.
WORKER_STATEMENT_TIMEOUT_MS = 1_800_000
# The science transaction is idle while the pipeline parses a file, so this bounds a
# leaked snapshot without killing a legitimate parse of a large upload (#658).
WORKER_IDLE_IN_TRANSACTION_TIMEOUT_MS = 900_000
# Nothing in ingestion waits on a row lock — claims use SKIP LOCKED — so a wait this
# long means a migration or another writer holds the table; failing fast leaves the
# attempt to the lease reaper.
WORKER_LOCK_TIMEOUT_MS = 30_000


def worker_session_options() -> str:
    """Return the libpq options applied to the worker engine's pooled sessions."""
    return (
        f"-c statement_timeout={WORKER_STATEMENT_TIMEOUT_MS}"
        f" -c idle_in_transaction_session_timeout={WORKER_IDLE_IN_TRANSACTION_TIMEOUT_MS}"
        f" -c lock_timeout={WORKER_LOCK_TIMEOUT_MS}"
    )


def create_worker_engine(database_url: str | None = None) -> Engine:
    """Create an engine whose sessions carry the worker role's statement guards."""
    return create_engine(
        database_url or DATABASE_URL,
        pool_size=POOL_SIZE,
        max_overflow=POOL_MAX_OVERFLOW,
        pool_timeout=POOL_TIMEOUT,
        pool_pre_ping=True,
        # Without this a DBAPI error logs every bound value, including whole
        # measurement rows from a bulk insert.
        hide_parameters=True,
        connect_args={
            "options": worker_session_options(),
            "application_name": WORKER_APPLICATION_NAME,
        },
    )
