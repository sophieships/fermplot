from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.run_status import RUN_ARCHIVED
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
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
    links = (
        select(SeedLink)
        .where(SeedLink.workspace_id == workspace_id)
        .order_by(SeedLink.transferred_at.nulls_last(), SeedLink.id)
    )
    return SeedTrain(
        runs=[SeedRun.model_validate(row, from_attributes=True) for row in db.execute(runs)],
        links=[SeedLinkRead.model_validate(row, from_attributes=True) for row in db.scalars(links)],
    )


def _identity(link: SeedLink) -> tuple[object, ...]:
    return (link.run_id, link.source_run_id, link.bank, link.lot, link.passage, link.transferred_at)


def _new_transfers(
    db: Session, workspace_id: UUID, links: list[SeedLink], *, skip_existing: bool
) -> dict[int, SeedLink]:
    existing = {
        _identity(link): link
        for link in db.scalars(
            select(SeedLink).where(
                SeedLink.workspace_id == workspace_id,
                SeedLink.run_id.in_({row.run_id for row in links}),
            )
        )
    }
    seen: dict[tuple[object, ...], int] = {}
    new = {}
    problems = []
    for row, link in enumerate(links, 1):
        key = _identity(link)
        if key in seen:
            problems.append(
                f"Row {row} has the same runs and time as row {seen[key]}. "
                "Add a time to each transfer, or remove the row if it is a repeat."
            )
        elif key not in existing:
            new[row] = link
        elif existing[key].volume_ml != link.volume_ml or not skip_existing:
            problems.append(
                f"Row {row} has the same runs and time as a recorded transfer. "
                "Add a time to each transfer, or remove the row if it is a repeat."
            )
        seen.setdefault(key, row)
    if problems:
        raise Refusal(RefusalKind.CONFLICT, SEED_CONFLICT, message=" ".join(problems))
    return new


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
            raise NotVisible()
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
        raise NotVisible()
    changes = (
        {1: links[0]}
        if change.remove
        else _new_transfers(db, workspace_id, links, skip_existing=change.skip_existing)
    )
    for row, link in changes.items():
        if any(
            RUN_ARCHIVED.holds(runs[id_].status)
            for id_ in (link.run_id, link.source_run_id)
            if id_ is not None
        ):
            raise Refusal(
                RefusalKind.CONFLICT,
                SEED_CONFLICT,
                message=f"Row {row}: restore archived runs before changing seed links.",
            )
        if change.remove:
            db.delete(link)
        else:
            db.add(link)
        try:
            db.flush()
        except IntegrityError as error:
            if (
                getattr(getattr(error.orig, "diag", None), "constraint_name", None)
                != "chk_seed_link_cycle"
            ):
                raise
            raise Refusal(
                RefusalKind.CONFLICT,
                SEED_CONFLICT,
                message=f"Row {row} would create a loop. Check the transfer direction.",
            ) from error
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
