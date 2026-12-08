"""Declared clock alignment of an elapsed-time source: its commands and its reads."""

from uuid import UUID, uuid4

from pydantic import JsonValue
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.clock import transaction_now
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.models.domain import (
    AuditAction,
    DataSource,
    DataSourceOriginProvenance,
    Run,
    SourceClockAlignment,
    SourceProfileRevision,
    TargetType,
    UploadedFile,
)
from app.schemas.clock_alignment import (
    ClockAlignmentRead,
    RunDataSourceListResponse,
    RunDataSourceRead,
)
from app.services.audit import stage_required_audit
from app.services.channel_rules import stale_rules_by_revision
from app.services.command_receipts import CommandContext, CommandResult
from app.services.run_data_revisions import bump_run_data_revisions
from app.services.source_profile_references import source_profile_references


def visible_data_source(db: Session, workspace_id: UUID, data_source_id: UUID) -> DataSource:
    """Return the data source inside the workspace, or the generic not-found refusal."""
    source = db.scalar(
        select(DataSource).where(
            DataSource.workspace_id == workspace_id, DataSource.id == data_source_id
        )
    )
    if source is None:
        raise NotVisible()
    return source


def list_run_data_sources(
    db: Session, workspace_id: UUID, run_id: UUID, *, limit: int, offset: int
) -> RunDataSourceListResponse:
    """Return a page of the run's data sources, oldest first, each with its alignment.

    Raises:
        NotVisible: when the run is not in the workspace.
    """
    if db.scalar(select(Run.id).where(Run.workspace_id == workspace_id, Run.id == run_id)) is None:
        raise NotVisible()
    scope = (DataSource.workspace_id == workspace_id, DataSource.run_id == run_id)
    total = db.scalar(select(func.count()).select_from(DataSource).where(*scope)) or 0
    rows = db.execute(
        select(DataSource, UploadedFile.filename, SourceClockAlignment)
        .outerjoin(
            UploadedFile,
            (UploadedFile.id == DataSource.uploaded_file_id)
            & (UploadedFile.workspace_id == DataSource.workspace_id),
        )
        .outerjoin(SourceClockAlignment, SourceClockAlignment.data_source_id == DataSource.id)
        .where(*scope)
        .order_by(DataSource.created_at, DataSource.id)
        .limit(limit)
        .offset(offset)
    ).all()
    profiles = source_profile_references(db, (source for source, _, _ in rows))
    pins = {
        source.channel_rules_revision_id
        for source, _, _ in rows
        if source.channel_rules_revision_id is not None
    }
    revisions = (
        db.scalars(
            select(SourceProfileRevision).where(
                SourceProfileRevision.workspace_id == workspace_id,
                SourceProfileRevision.id.in_(pins),
            )
        )
        if pins
        else ()
    )
    stale_pins = stale_rules_by_revision(db, revisions)
    return RunDataSourceListResponse(
        run_id=run_id,
        data_sources=[
            RunDataSourceRead(
                id=source.id,
                source_type=source.source_type,
                source_kind=source.source_kind,
                source_name=source.source_name,
                filename=filename,
                created_at=source.created_at,
                origin_provenance=source.origin_provenance,
                clock_alignment=(
                    None
                    if alignment is None
                    else ClockAlignmentRead(
                        kind=alignment.kind,
                        actor_name=alignment.actor_name,
                        declared_at=alignment.declared_at,
                    )
                ),
                source_profile=profiles.get(source.id),
                channel_rules_revision_id=source.channel_rules_revision_id,
                rules_stale=source.channel_rules_revision_id in stale_pins,
            )
            for source, filename, alignment in rows
        ],
        total=total,
        limit=limit,
        offset=offset,
    )


def alignment_evidence(alignment: SourceClockAlignment) -> dict[str, JsonValue]:
    """Return the alignment as the audit log and the window evidence retain it."""
    return {
        "id": str(alignment.id),
        "data_source_id": str(alignment.data_source_id),
        "kind": alignment.kind,
        "principal_id": str(alignment.principal_id),
        "actor_name": alignment.actor_name,
        "declared_at": alignment.declared_at.isoformat(),
    }


def source_alignment(
    db: Session, run_id: UUID, data_source_id: UUID, *, lock: bool = False
) -> SourceClockAlignment | None:
    """Return the alignment declared on a source of the run, if there is one."""
    statement = select(SourceClockAlignment).where(
        SourceClockAlignment.data_source_id == data_source_id,
        SourceClockAlignment.run_id == run_id,
    )
    return db.scalar(statement.with_for_update() if lock else statement)


def _locked(
    db: Session, context: CommandContext, data_source_id: UUID
) -> tuple[Run, DataSource, SourceClockAlignment | None]:
    source = visible_data_source(db, context.workspace_id, data_source_id)
    run = db.scalars(
        select(Run)
        .where(Run.workspace_id == context.workspace_id, Run.id == source.run_id)
        .with_for_update()
    ).one()
    return run, source, source_alignment(db, run.id, source.id, lock=True)


def _result(
    db: Session,
    context: CommandContext,
    run: Run,
    source: DataSource,
    *,
    before: dict[str, JsonValue] | None = None,
    after: dict[str, JsonValue] | None = None,
) -> CommandResult:
    data_revision = run.data_revision
    if before != after:
        stage_required_audit(
            db,
            ctx=context.audit,
            action=AuditAction.UPDATE,
            target_type=TargetType.DATA_SOURCE,
            target_id=str(source.id),
            before={"run_id": str(run.id), "clock_alignment": before},
            after={"run_id": str(run.id), "clock_alignment": after},
            workspace_id=source.workspace_id,
        )
        (revision,) = bump_run_data_revisions(
            db, workspace_id=source.workspace_id, run_ids=[run.id]
        )
        data_revision = revision.data_revision
    return CommandResult(
        status_code=200,
        result_kind="data_source",
        result_id=source.id,
        record_revision=data_revision,
        context_revision=None,
    )


def declare_clock_alignment(
    db: Session, context: CommandContext, data_source_id: UUID, kind: str
) -> CommandResult:
    """Record that the zero of the source's elapsed time is the run's zero.

    A source that already carries the alignment keeps its first declaration.

    Raises:
        Refusal: ``clock_alignment_requires_relative_frame`` when the source's time is not
            elapsed time only.
    """
    run, source, alignment = _locked(db, context, data_source_id)
    if source.origin_provenance != DataSourceOriginProvenance.RELATIVE_FRAME:
        raise Refusal(RefusalKind.INVALID, "clock_alignment_requires_relative_frame")
    if alignment is not None:
        evidence = alignment_evidence(alignment)
        return _result(db, context, run, source, before=evidence, after=evidence)
    alignment = SourceClockAlignment(
        id=uuid4(),
        workspace_id=source.workspace_id,
        run_id=run.id,
        data_source_id=source.id,
        kind=kind,
        principal_id=context.actor.id,
        actor_name=context.audit.actor_name,
        declared_at=transaction_now(db),
    )
    db.add(alignment)
    db.flush()
    return _result(db, context, run, source, after=alignment_evidence(alignment))


def withdraw_clock_alignment(
    db: Session, context: CommandContext, data_source_id: UUID
) -> CommandResult:
    """Delete the source's declared alignment, so its phase and event windows refuse again."""
    run, source, alignment = _locked(db, context, data_source_id)
    if alignment is None:
        return _result(db, context, run, source)
    before = alignment_evidence(alignment)
    db.delete(alignment)
    db.flush()
    return _result(db, context, run, source, before=before)
