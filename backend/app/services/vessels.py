"""Read and administer vessels and assign them to runs in their workspace."""

from uuid import UUID

from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from app.auth import assert_record_revision
from app.core.listing import keyset_page
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.models.domain import AuditAction, Run, RunTemplate, TargetType, Vessel
from app.schemas.vessels import RunVesselSet, VesselFields, VesselPage, VesselRead
from app.services.audit import stage_required_audit
from app.services.command_receipts import CommandContext, CommandResult
from app.services.run_commands import locked_run
from app.services.run_data_revisions import bump_run_data_revisions

VESSEL_IN_USE = "vessel_in_use"


def list_vessels(db: Session, workspace_id: UUID, limit: int, cursor: str | None) -> VesselPage:
    """Page the workspace's vessels in descending creation order."""
    rows, next_cursor = keyset_page(
        db,
        select(Vessel).where(Vessel.workspace_id == workspace_id),
        scope=f"vessels:{workspace_id}",
        cursor=cursor,
        limit=limit,
        moment=Vessel.created_at,
        identity=Vessel.id,
    )
    return VesselPage(
        items=[VesselRead.model_validate(row, from_attributes=True) for row in rows],
        next_cursor=next_cursor,
    )


def visible_vessel(
    db: Session,
    workspace_id: UUID,
    vessel_id: UUID,
    *,
    lock: bool = False,
    share: bool = False,
) -> Vessel:
    """Return the vessel in the active workspace or refuse it as hidden."""
    query = select(Vessel).where(Vessel.workspace_id == workspace_id, Vessel.id == vessel_id)
    if lock:
        query = query.with_for_update(read=share).execution_options(populate_existing=True)
    row = db.scalar(query)
    if row is None:
        raise NotVisible()
    return row


def _result(row: Vessel, status_code: int = 200) -> CommandResult:
    return CommandResult(status_code, "vessel", row.id, row.record_revision, None)


def create_vessel(db: Session, ctx: CommandContext, fields: VesselFields) -> CommandResult:
    """Store new equipment and its audit evidence in the command transaction."""
    row = Vessel(workspace_id=ctx.workspace_id, **fields.model_dump())
    db.add(row)
    db.flush()
    stage_required_audit(
        db,
        ctx=ctx.audit,
        action=AuditAction.CREATE,
        target_type=TargetType.VESSEL,
        target_id=str(row.id),
        after=fields.model_dump(mode="json"),
        workspace_id=ctx.workspace_id,
    )
    return _result(row, 201)


def _assigned_runs(row: Vessel) -> Select[UUID]:
    return select(Run.id).where(Run.workspace_id == row.workspace_id, Run.vessel_id == row.id)


def update_vessel(
    db: Session,
    ctx: CommandContext,
    vessel_id: UUID,
    fields: VesselFields,
) -> CommandResult:
    """Replace the record at the supplied revision and refresh linked runs."""
    row = visible_vessel(db, ctx.workspace_id, vessel_id, lock=True)
    assert_record_revision("vessel", row.id, row.record_revision, ctx.request.precondition)
    before = VesselFields.model_validate(row, from_attributes=True)
    if before == fields:
        return _result(row)
    for name, value in fields.model_dump().items():
        setattr(row, name, value)
    row.record_revision += 1
    linked = db.scalars(_assigned_runs(row).order_by(Run.id).with_for_update()).all()
    bump_run_data_revisions(db, workspace_id=row.workspace_id, run_ids=linked)
    stage_required_audit(
        db,
        ctx=ctx.audit,
        action=AuditAction.UPDATE,
        target_type=TargetType.VESSEL,
        target_id=str(row.id),
        before=before.model_dump(mode="json"),
        after=fields.model_dump(mode="json"),
        workspace_id=ctx.workspace_id,
    )
    return _result(row)


def delete_vessel(
    db: Session,
    ctx: CommandContext,
    vessel_id: UUID,
) -> CommandResult:
    """Delete unassigned equipment at the supplied revision."""
    row = visible_vessel(db, ctx.workspace_id, vessel_id, lock=True)
    assert_record_revision("vessel", row.id, row.record_revision, ctx.request.precondition)
    linked_templates = select(RunTemplate.id).where(
        RunTemplate.workspace_id == row.workspace_id, RunTemplate.vessel_id == vessel_id
    )
    if db.scalar(select(_assigned_runs(row).exists() | linked_templates.exists())) is True:
        raise Refusal(RefusalKind.CONFLICT, VESSEL_IN_USE)
    stage_required_audit(
        db,
        ctx=ctx.audit,
        action=AuditAction.DELETE,
        target_type=TargetType.VESSEL,
        target_id=str(row.id),
        before=VesselFields.model_validate(row, from_attributes=True).model_dump(mode="json"),
        workspace_id=ctx.workspace_id,
    )
    db.delete(row)
    return _result(row)


def set_run_vessel(
    db: Session,
    ctx: CommandContext,
    run_id: UUID,
    assignment: RunVesselSet,
) -> CommandResult:
    """Assign a vessel and bind the reviewed reporting interval to that equipment."""
    vessel_id = assignment.vessel_id
    if vessel_id is not None:
        # Take the vessel lock first to match the order used by equipment edits.
        visible_vessel(db, ctx.workspace_id, vessel_id, lock=True, share=True)
    run = locked_run(db, ctx, run_id)
    db.refresh(run)
    before = run.vessel_id
    revision = run.data_revision
    prior = run.scale_window
    window = prior if before == vessel_id else None
    if "scale_window" in assignment.model_fields_set:
        window = (
            assignment.scale_window.model_dump(mode="json") if assignment.scale_window else None
        )
    if before != vessel_id or prior != window:
        run.vessel_id = vessel_id
        run.scale_window = window
        db.flush()
        (changed,) = bump_run_data_revisions(db, workspace_id=ctx.workspace_id, run_ids=[run.id])
        revision = changed.data_revision
        stage_required_audit(
            db,
            ctx=ctx.audit,
            action=AuditAction.UPDATE,
            target_type=TargetType.RUN,
            target_id=str(run.id),
            before={
                "vessel_id": str(before) if before is not None else None,
                "scale_window": prior,
            },
            after={
                "vessel_id": str(vessel_id) if vessel_id is not None else None,
                "scale_window": window,
            },
            workspace_id=ctx.workspace_id,
        )
    return CommandResult(200, "run", run.id, revision, None)
