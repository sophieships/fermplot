from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import workspace_not_found
from app.core.run_status import RUN_ARCHIVED
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import AuditAction, Run, SeedLink, TargetType
from app.schemas.seed_links import SeedLinkChange, SeedLinkRead, SeedRun, SeedTrain
from app.services.audit import stage_required_audit
from app.services.command_receipts import CommandContext, CommandResult

SEED_CONFLICT = "seed_link_conflict"


def read_seed_train(db: Session, workspace_id: UUID) -> SeedTrain:
    runs = (
        select(Run.id, Run.name, Run.strain, Run.status)
        .where(Run.workspace_id == workspace_id)
        .order_by(Run.name, Run.id)
    )
    links = select(SeedLink).where(SeedLink.workspace_id == workspace_id).order_by(SeedLink.id)
    return SeedTrain(
        runs=[SeedRun.model_validate(row, from_attributes=True) for row in db.execute(runs)],
        links=[SeedLinkRead.model_validate(row, from_attributes=True) for row in db.scalars(links)],
    )


def change_seed_links(
    db: Session, context: CommandContext, run_id: UUID, change: SeedLinkChange
) -> CommandResult:
    workspace_id = context.workspace_id
    if change.remove:
        link = db.scalar(
            select(SeedLink)
            .where(SeedLink.workspace_id == workspace_id, SeedLink.id == change.remove)
            .with_for_update()
        )
        if link is None:
            raise workspace_not_found()
        links = [link]
    else:
        links = [
            SeedLink(id=uuid4(), workspace_id=workspace_id, **item.model_dump())
            for item in change.add
        ]
    ids = {link.run_id for link in links} | {
        link.source_run_id for link in links if link.source_run_id
    }
    runs = {
        run.id: run
        for run in db.scalars(
            select(Run)
            .where(Run.workspace_id == workspace_id, Run.id.in_(ids))
            .order_by(Run.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    }
    if run_id not in ids or ids != runs.keys():
        raise workspace_not_found()
    if any(RUN_ARCHIVED.holds(run.status) for run in runs.values()):
        raise Refusal(
            RefusalKind.CONFLICT,
            SEED_CONFLICT,
            message="Restore archived runs before changing seed links.",
        )
    if change.remove:
        db.delete(links[0])
    else:
        db.add_all(links)
    try:
        db.flush()
    except IntegrityError as error:
        constraint = getattr(getattr(error.orig, "diag", None), "constraint_name", None)
        message = {
            "chk_seed_link_cycle": "A seed link would create a loop. Check the transfer direction.",
            "uq_seed_link": "This seed link already exists. Remove the duplicate and try again.",
        }.get(constraint)
        if message is None:
            raise
        raise Refusal(RefusalKind.CONFLICT, SEED_CONFLICT, message=message) from error
    for link in links:
        evidence = {
            "seed_link": SeedLinkRead.model_validate(link, from_attributes=True).model_dump(
                mode="json"
            )
        }
        stage_required_audit(
            db,
            ctx=context.audit,
            action=AuditAction.UPDATE,
            target_type=TargetType.RUN,
            target_id=str(link.run_id),
            workspace_id=workspace_id,
            before=evidence if change.remove else None,
            after=None if change.remove else evidence,
        )
    return CommandResult(200, "run", run_id, runs[run_id].data_revision, None)
