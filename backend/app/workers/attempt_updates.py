"""Control writes for worker threads: short bounded sessions and registered backends."""

from datetime import datetime
from typing import Protocol

from sqlalchemy import Connection, Engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.core.attempt_policies import TERMINATE_WAIT_SECONDS
from app.db.engines import create_utc_engine

CONTROL_LOCK_TIMEOUT_MS = 2_000
CONTROL_STATEMENT_TIMEOUT_MS = 5_000
NO_BACKEND = {"backend_pid": None, "backend_start": None, "backend_application_name": None}


class RegisteredBackend(Protocol):
    """A control row that may name exactly one live scientific database backend."""

    backend_pid: int | None
    backend_start: datetime | None
    backend_application_name: str | None


def control_engine(database_url: str, application_name: str) -> Engine:
    """Create an unpooled engine for short fenced control writes under one visible name."""
    return create_utc_engine(
        database_url,
        poolclass=NullPool,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={"application_name": application_name},
    )


def bound_control_session(db: Session) -> None:
    """Apply the short control-write timeouts to one transaction."""
    db.execute(text(f"SET LOCAL lock_timeout = {CONTROL_LOCK_TIMEOUT_MS}"))
    db.execute(text(f"SET LOCAL statement_timeout = {CONTROL_STATEMENT_TIMEOUT_MS}"))


def stop_registered_backend(db: Session, row: RegisteredBackend, *, terminate: bool) -> bool:
    """Request cancellation or bounded termination; return true only for confirmed absence."""
    if row.backend_pid is None:
        return True
    bound_control_session(db)
    # A cached activity snapshot cannot prove that the registered backend is now absent.
    db.execute(text("SELECT pg_stat_clear_snapshot()"))
    function = "pg_terminate_backend(pid, :wait_ms)" if terminate else "pg_cancel_backend(pid)"
    result = db.execute(
        text(
            f"SELECT {function} FROM pg_stat_activity"
            " WHERE pid = :pid AND backend_start = :started AND application_name = :name"
        ),
        {
            "pid": row.backend_pid,
            "started": row.backend_start,
            "name": row.backend_application_name,
            "wait_ms": int(TERMINATE_WAIT_SECONDS * 1000),
        },
    ).scalar_one_or_none()
    return result is None or (terminate and result is True)


def name_backend(connection: Connection, application_name: str) -> dict[str, int | datetime | str]:
    """Name the scientific connection and return the backend columns that identify it."""
    connection.execute(
        text("SELECT set_config('application_name', :name, false)"),
        {"name": application_name},
    )
    pid, backend_start = connection.execute(
        text("SELECT pid, backend_start FROM pg_stat_activity WHERE pid = pg_backend_pid()")
    ).one()
    return {
        "backend_pid": pid,
        "backend_start": backend_start,
        "backend_application_name": application_name,
    }
