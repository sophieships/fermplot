"""Run status moves: the declared compare-and-set, its fences and the publication audit row."""

from collections.abc import Mapping
from uuid import UUID

from sqlalchemy import ColumnElement, exists, or_, select
from sqlalchemy.orm import Session

from app.core.run_status import RUN_STATUS, RunStatus, RunStatusActor
from app.core.state_machine import Transition, transition
from app.models.domain import AssayResult, AuditAction, MeasurementChannel, Run, TargetType
from app.services.audit import log_event
from app.services.audit_context import AuditContext


def _curated_generation() -> ColumnElement[bool]:
    return or_(
        exists().where(MeasurementChannel.run_id == Run.id),
        exists().where(AssayResult.run_id == Run.id),
    )


def has_curated_generation(db: Session, run_id: UUID) -> bool:
    """Return whether the run has stored measurement channels or assay results."""
    return bool(db.scalar(select(_curated_generation().label("curated")).where(Run.id == run_id)))


def _fences(source: str, target: str) -> tuple[ColumnElement[bool], ...]:
    if target == RunStatus.COMPLETED:
        return (_curated_generation(),)
    if (source, target) == (RunStatus.COMPLETED, RunStatus.DRAFT):
        return (~_curated_generation(),)
    return ()


def move_run_status(
    db: Session, run: Run, *, source: str, target: str, actor: RunStatusActor
) -> Transition | None:
    """Move the run from ``source`` to ``target`` if it is still there and its fence holds."""
    return transition(
        db,
        RUN_STATUS,
        Run.status,
        where=Run.id == run.id,
        source=source,
        target=target,
        actor=actor,
        fences=_fences(source, target),
    )


def publish_run_status(
    db: Session,
    run: Run,
    ctx: AuditContext,
    *,
    source: str,
    target: str,
    alongside: Mapping[str, tuple[object, object]] | None = None,
) -> bool:
    """Make a publication's move only if the run is still in ``source``, with its audit row.

    ``alongside`` names the other run fields the caller changes only when the move
    applies, each as its value before and after, so the same audit row records them.

    Returns:
        Whether the run moved.
    """
    moved = move_run_status(
        db, run, source=source, target=target, actor=RunStatusActor.PUBLICATION
    )
    if moved is None:
        return False
    log_event(
        db,
        ctx=ctx,
        action=AuditAction.UPDATE,
        target_type=TargetType.RUN,
        target_id=str(run.id),
        before={**moved.before, **{name: pair[0] for name, pair in (alongside or {}).items()}},
        after={**moved.after, **{name: pair[1] for name, pair in (alongside or {}).items()}},
        workspace_id=run.workspace_id,
        strict=True,
    )
    return True
