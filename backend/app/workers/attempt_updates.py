"""Write unfinished response, artifact and preview attempts through their ownership tokens."""

from uuid import UUID

from sqlalchemy import ColumnElement, Connection, Engine, text, update
from sqlalchemy.orm import Session

from app.models.domain import (
    ArtifactMaterializationAttempt,
    ResponseJobAttempt,
    ScientificPreviewAttempt,
)

CONTROL_LOCK_TIMEOUT_MS = 2_000
CONTROL_STATEMENT_TIMEOUT_MS = 5_000

type AttemptModel = (
    type[ResponseJobAttempt]
    | type[ArtifactMaterializationAttempt]
    | type[ScientificPreviewAttempt]
)


def bound_control_session(db: Session) -> None:
    """Apply the short control-write timeouts to one transaction."""
    db.execute(text(f"SET LOCAL lock_timeout = {CONTROL_LOCK_TIMEOUT_MS}"))
    db.execute(text(f"SET LOCAL statement_timeout = {CONTROL_STATEMENT_TIMEOUT_MS}"))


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
    return result.rowcount == 1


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
    connection.execute(
        text("SELECT set_config('application_name', :name, false)"),
        {"name": application_name},
    )
    pid, backend_start = connection.execute(
        text("SELECT pid, backend_start FROM pg_stat_activity WHERE pid = pg_backend_pid()")
    ).one()
    values = {
        "backend_pid": pid,
        "backend_start": backend_start,
        "backend_application_name": application_name,
    }
    return _record_backend(control, model, attempt_id, token, values, *fence)


def clear_attempt_backend(
    control: Engine, model: AttemptModel, attempt_id: UUID, token: UUID
) -> None:
    """Forget the recorded backend identity of the matching unfinished attempt."""
    values = {"backend_pid": None, "backend_start": None, "backend_application_name": None}
    _record_backend(control, model, attempt_id, token, values)
