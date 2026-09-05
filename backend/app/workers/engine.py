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

# Bounds a hung statement, and with it any wait for a row lock: the pipeline waits on
# real ones (run_data_revisions, run_temporal_boundaries, the curation-replay source
# lock), so an engine-wide lock_timeout would fail those waits instead of bounding
# them. Lease writes set their own far shorter pair through bound_lease_session.
WORKER_STATEMENT_TIMEOUT_MS = 1_800_000
# The science transaction is open and idle for the whole of a pure-Python parse, so
# this is a ceiling on one file's parse as well as on a leaked snapshot (#658). The
# 50 MB upload cap keeps a real parse orders of magnitude below it.
WORKER_IDLE_IN_TRANSACTION_TIMEOUT_MS = 900_000


def worker_session_options() -> str:
    """Return the libpq options applied to the worker engine's pooled sessions."""
    return (
        f"-c statement_timeout={WORKER_STATEMENT_TIMEOUT_MS}"
        f" -c idle_in_transaction_session_timeout={WORKER_IDLE_IN_TRANSACTION_TIMEOUT_MS}"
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
