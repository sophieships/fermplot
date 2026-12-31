"""Discussion references never enter scientific inputs or retain text in the audit trail."""

from collections.abc import Iterator
from uuid import UUID, uuid4

from sqlalchemy import Select, case, func, select
from sqlalchemy.orm import Session

from app.auth import assert_admitted_workspace_role
from app.core.clock import transaction_now
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.models.domain import AuditAction, MeasurementChannel, Note, Run, TargetType
from app.schemas.notes import NoteCreate, NoteEdit, NoteRead, Subject
from app.services.audit import stage_required_audit
from app.services.command_receipts import CommandContext, CommandResult
from app.services.experiments import visible_experiment
from app.services.run_commands import visible_run


def require_subject(db: Session, workspace_id: UUID, subject: Subject, subject_id: UUID) -> None:
    if subject == "run":
        visible_run(db, workspace_id, subject_id)
    else:
        visible_experiment(db, workspace_id, subject_id)


def _notes(workspace_id: UUID, subject: Subject, subject_id: UUID) -> Select[Note]:
    owner = Note.run_id if subject == "run" else Note.experiment_id
    return select(Note).where(Note.workspace_id == workspace_id, owner == subject_id)


def _point_hours(note: Note | type[Note]) -> Select[float]:
    channel = MeasurementChannel
    position = func.array_position(channel.row_index, note.row_index)
    return select(channel.time_hours[position]).where(
        channel.workspace_id == note.workspace_id,
        channel.run_id == note.run_id,
        channel.data_source_id == note.data_source_id,
        channel.column_name == note.column_name,
        position.is_not(None),
    )


def _read(db: Session, query: Select[Note]) -> Iterator[NoteRead]:
    # A reprocess may move or remove the cell. Never mark its old hour on the new plot.
    hours = case(
        (Note.data_source_id.is_not(None), _point_hours(Note).scalar_subquery()),
        else_=Note.time_hours,
    )
    rows = (
        query.add_columns(Run.name, hours)
        .outerjoin(Run, Run.id == Note.run_id)
        .order_by(Note.created_at, Note.id)
        .execution_options(yield_per=500)
    )
    for row, run_name, elapsed in db.execute(rows):
        record = NoteRead.model_validate(row, from_attributes=True)
        record.run_name = run_name
        record.time_hours = elapsed
        yield record


def list_notes(
    db: Session, workspace_id: UUID, subject: Subject, subject_id: UUID
) -> list[NoteRead]:
    return list(_read(db, _notes(workspace_id, subject, subject_id)))


def export_notes(
    db: Session, workspace_id: UUID, run_id: UUID | None = None
) -> Iterator[dict[str, object]]:
    query = select(Note).where(Note.workspace_id == workspace_id)
    if run_id is not None:
        query = query.where(Note.run_id == run_id)
    for row in _read(db, query):
        yield row.model_dump(mode="json")


def _create(
    db: Session, ctx: CommandContext, subject: Subject, subject_id: UUID, body: NoteCreate
) -> Note:
    note = Note(
        id=uuid4(),
        workspace_id=ctx.workspace_id,
        principal_id=ctx.actor.id,
        actor_name=ctx.audit.actor_name,
        created_at=transaction_now(db),
        text=body.text,
        run_id=subject_id if subject == "run" else body.run_id,
        experiment_id=subject_id if subject == "experiment" else None,
        parent_id=body.parent_id,
        time_hours=body.time_hours,
    )
    if body.parent_id:
        parent = db.scalar(
            _notes(ctx.workspace_id, subject, subject_id)
            .where(Note.id == body.parent_id, Note.parent_id.is_(None), Note.text.is_not(None))
            .with_for_update()
        )
        if parent is None:
            raise NotVisible()
        note.run_id, note.experiment_id = parent.run_id, parent.experiment_id
    if body.run_id:
        run = visible_run(db, ctx.workspace_id, body.run_id)
        if subject != "experiment" or run.experiment_id != subject_id:
            raise NotVisible()
    if (body.point or body.time_hours is not None) and note.run_id is None:
        raise NotVisible()
    if point := body.point:
        note.data_source_id = point.data_source_id
        note.column_name = point.column_name
        note.row_index = point.row_index
        if db.scalar(_point_hours(note)) is None:
            raise NotVisible()
    db.add(note)
    return note


def write_note(
    db: Session,
    ctx: CommandContext,
    subject: Subject,
    subject_id: UUID,
    note_id: UUID | None,
    body: NoteEdit | NoteCreate | None,
) -> CommandResult:
    if isinstance(body, NoteCreate):
        note = _create(db, ctx, subject, subject_id, body)
        action = AuditAction.CREATE
    else:
        note = db.scalar(
            _notes(ctx.workspace_id, subject, subject_id)
            .where(Note.id == note_id, Note.text.is_not(None))
            .with_for_update()
        )
        if note is None:
            raise NotVisible()
        if note.principal_id != ctx.actor.id:
            assert_admitted_workspace_role(ctx.actor, "admin")
        if body is None:
            action = AuditAction.DELETE
            note.text = None
            note.time_hours = note.data_source_id = note.column_name = note.row_index = None
        else:
            if note.edited_at != body.edited_at:
                raise Refusal(RefusalKind.CONFLICT, "note_changed")
            if note.text == body.text:
                return CommandResult(200, "note", note.id, None, None)
            action = AuditAction.UPDATE
            note.text = body.text
            note.edited_at = transaction_now(db)
    stage_required_audit(
        db,
        ctx=ctx.audit,
        action=action,
        target_type=TargetType(subject),
        target_id=str(subject_id),
        after={"note_id": str(note.id)},
        workspace_id=ctx.workspace_id,
    )
    return CommandResult(200, "note", note.id, None, None)
