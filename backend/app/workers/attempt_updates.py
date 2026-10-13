"""Write and close leased attempts through their ownership tokens."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import ColumnElement, Connection, Engine, select, text, update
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
type ContainedAttempt = (
    ResponseJobAttempt | ArtifactMaterializationAttempt | ScientificPreviewAttempt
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
    """Finish a locked attempt and release it once child exit and backend absence are proven.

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
