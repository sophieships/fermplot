"""Control writes for worker threads: short bounded sessions, backends and preview attempts."""

from datetime import datetime
from typing import Protocol
from uuid import UUID

from sqlalchemy import ColumnElement, Connection, Engine, create_engine, select, text, update
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.db.results import affected_rows
from app.services.attempt_state import AttemptModel, ContainedAttempt

CONTROL_LOCK_TIMEOUT_MS = 2_000
CONTROL_STATEMENT_TIMEOUT_MS = 5_000
BACKEND_TERMINATE_WAIT_MS = 1_000


class RegisteredBackend(Protocol):
    """A control row that may name exactly one live scientific database backend."""

    backend_pid: int | None
    backend_start: datetime | None
    backend_application_name: str | None


def control_engine(database_url: str, application_name: str) -> Engine:
    """Create an unpooled engine for short fenced control writes under one visible name."""
    return create_engine(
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
    function = (
        "pg_terminate_backend(pid, :wait_ms)" if terminate else "pg_cancel_backend(pid)"
    )
    result = db.execute(
        text(
            f"SELECT {function} FROM pg_stat_activity"
            " WHERE pid = :pid AND backend_start = :started AND application_name = :name"
        ),
        {
            "pid": row.backend_pid,
            "started": row.backend_start,
            "name": row.backend_application_name,
            "wait_ms": BACKEND_TERMINATE_WAIT_MS,
        },
    ).scalar_one_or_none()
    return result is None or (terminate and result is True)


def update_unfinished_attempt(
    db: Session,
    model: AttemptModel,
    attempt_id: UUID,
    token: UUID,
    values: dict,
    *fence: ColumnElement[bool],
) -> bool:
    """Update the matching unfinished attempt without committing the caller's transaction."""
    result = db.execute(
        update(model)
        .where(model.id == attempt_id, model.token == token, model.finished_at.is_(None), *fence)
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    return affected_rows(result) == 1


def lock_unreleased_attempt[Attempt](
    db: Session, model: type[Attempt], attempt_id: UUID, token: UUID, *fence: ColumnElement[bool]
) -> Attempt | None:
    """Lock the matching unreleased attempt, or return None for a stale owner."""
    return db.execute(
        select(model)
        .where(model.id == attempt_id, model.token == token, model.released_at.is_(None), *fence)
        .with_for_update()
    ).scalar_one_or_none()


def close_attempt(
    attempt: ContainedAttempt, code: str, moment: datetime, *, exit_confirmed: bool,
    backend_confirmed: bool,
) -> tuple[str, bool]:
    """Finish a locked attempt and release it once its exit and backend absence are proven.

    An attempt finished earlier keeps its own terminal reason. Returns that reason and
    whether the attempt is now released.
    """
    if attempt.finished_at is None:
        attempt.finished_at = moment
        attempt.terminal_reason = code
    else:
        code = attempt.terminal_reason
    if exit_confirmed and attempt.exit_confirmed_at is None:
        attempt.exit_confirmed_at = moment
    released = exit_confirmed and backend_confirmed
    if released:
        attempt.backend_pid = attempt.backend_start = attempt.backend_application_name = None
        attempt.released_at = moment
    return code, released


def _record_backend(
    control: Engine,
    model: AttemptModel,
    attempt_id: UUID,
    token: UUID,
    values: dict,
    *fence: ColumnElement[bool],
) -> bool:
    with Session(control) as db:
        bound_control_session(db)
        matched = update_unfinished_attempt(db, model, attempt_id, token, values, *fence)
        db.commit()
    return matched


def name_backend(connection: Connection, application_name: str) -> dict:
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


def register_attempt_backend(
    control: Engine,
    connection: Connection,
    model: AttemptModel,
    attempt_id: UUID,
    token: UUID,
    application_name: str,
    *fence: ColumnElement[bool],
) -> bool:
    """Name the scientific connection and record its PID and start time on the attempt.

    False means the fenced update matched no row and nothing was recorded.
    """
    values = name_backend(connection, application_name)
    return _record_backend(control, model, attempt_id, token, values, *fence)


def clear_attempt_backend(
    control: Engine, model: AttemptModel, attempt_id: UUID, token: UUID
) -> None:
    """Forget the recorded backend identity of the matching unfinished attempt."""
    values = {"backend_pid": None, "backend_start": None, "backend_application_name": None}
    _record_backend(control, model, attempt_id, token, values)
