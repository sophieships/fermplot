"""Declared clock alignment of an elapsed-time source: its commands and its reads."""

from uuid import UUID, uuid4

from pydantic import JsonValue
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.clock import transaction_now
from app.core.ingestion_status import INGESTION_ACTIVE, INGESTION_FAILED
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.models.domain import (
    AuditAction,
    DataSource,
    DataSourceKind,
    DataSourceOriginProvenance,
    IngestionJob,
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
from app.services import ingestion_failure_messages
from app.services.audit import stage_required_audit
from app.services.audit_context import AuditContext
from app.services.channel_rules import stale_rules_by_revision
from app.services.command_receipts import CommandContext, CommandResult
from app.services.import_omissions import import_reports, omission_page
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
    db: Session,
    workspace_id: UUID,
    run_id: UUID,
    *,
    limit: int,
    offset: int,
    omission_offset: int = 0,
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
    reports = import_reports(db, (source.id for source, _, _ in rows))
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
    replacements = {
        source.replaced_by_id for source, _, _ in rows if source.replaced_by_id is not None
    }
    pending = set()
    failed = {}
    if replacements:
        for job in db.scalars(
            select(IngestionJob)
            .where(IngestionJob.data_source_id.in_(replacements))
            .distinct(IngestionJob.data_source_id)
            .order_by(
                IngestionJob.data_source_id, IngestionJob.created_at.desc(), IngestionJob.id.desc()
            )
        ):
            if INGESTION_ACTIVE.holds(job.status):
                pending.add(job.data_source_id)
            elif INGESTION_FAILED.holds(job.status):
                detail = job.error_detail if isinstance(job.error_detail, dict) else {}
                failed[job.data_source_id] = ingestion_failure_messages.safe_failure_message(
                    detail.get("code"), detail
                )
    return RunDataSourceListResponse(
        run_id=run_id,
        data_sources=[
            RunDataSourceRead(
                id=source.id,
                removed=source.removed_at is not None,
                replacing=source.replaced_by_id in pending,
                replacement_error=failed.get(source.replaced_by_id)
                if source.replaced_by_id is not None
                else None,
                source_type=source.source_type,
                source_kind=source.source_kind,
                source_name=source.source_name,
                filename=source.source_name
                if source.source_kind == DataSourceKind.EVENTS
                else filename,
                created_at=source.created_at,
                origin_provenance=(
                    None
                    if source.origin_provenance is None
                    else DataSourceOriginProvenance(source.origin_provenance).value
                ),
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
                omissions=omission_page(reports[source.id].omissions, omission_offset)
                if source.id in reports
                else [],
                clock_review=reports[source.id].clock if source.id in reports else None,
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
    db.refresh(source, with_for_update=True)
    if source.removed_at is not None:
        raise NotVisible()
    return run, source, source_alignment(db, run.id, source.id, lock=True)


def _result(source: DataSource, data_revision: int) -> CommandResult:
    return CommandResult(
        status_code=200,
        result_kind="data_source",
        result_id=source.id,
        record_revision=data_revision,
        context_revision=None,
    )


def _record_alignment_change(
    db: Session,
    audit: AuditContext,
    run: Run,
    source: DataSource,
    *,
    before: dict[str, JsonValue] | None = None,
    after: dict[str, JsonValue] | None = None,
) -> int:
    stage_required_audit(
        db,
        ctx=audit,
        action=AuditAction.UPDATE,
        target_type=TargetType.DATA_SOURCE,
        target_id=str(source.id),
        before={"run_id": str(run.id), "clock_alignment": before},
        after={"run_id": str(run.id), "clock_alignment": after},
        workspace_id=source.workspace_id,
    )
    (revision,) = bump_run_data_revisions(db, workspace_id=source.workspace_id, run_ids=[run.id])
    return revision.data_revision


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
    revision = record_clock_alignment(db, run, source, kind, context.audit, existing=alignment)
    return _result(source, revision)


def record_clock_alignment(
    db: Session,
    run: Run,
    source: DataSource,
    kind: str,
    audit: AuditContext,
    *,
    existing: SourceClockAlignment | None = None,
) -> int:
    """Align a newly ingested or locked relative-frame source, keeping its first declaration."""
    if source.origin_provenance != DataSourceOriginProvenance.RELATIVE_FRAME:
        raise Refusal(RefusalKind.INVALID, "clock_alignment_requires_relative_frame")
    if existing is not None:
        return run.data_revision
    if audit.principal_id is None:
        raise ValueError("A clock alignment requires a principal")
    alignment = SourceClockAlignment(
        id=uuid4(),
        workspace_id=source.workspace_id,
        run_id=run.id,
        data_source_id=source.id,
        kind=kind,
        principal_id=audit.principal_id,
        actor_name=audit.actor_name,
        declared_at=transaction_now(db),
    )
    db.add(alignment)
    db.flush()
    return _record_alignment_change(db, audit, run, source, after=alignment_evidence(alignment))


def withdraw_clock_alignment(
    db: Session, context: CommandContext, data_source_id: UUID
) -> CommandResult:
    """Delete the source's declared alignment, so its phase and event windows refuse again."""
    run, source, alignment = _locked(db, context, data_source_id)
    if alignment is None:
        return _result(source, run.data_revision)
    before = alignment_evidence(alignment)
    db.delete(alignment)
    db.flush()
    revision = _record_alignment_change(db, context.audit, run, source, before=before)
    return _result(source, revision)
