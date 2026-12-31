"""Review and publish changes to imported files."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.ingestion_queue import active_ingestion_job
from app.core.digests import payload_digest
from app.core.run_status import RunStatus
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.models.domain import AuditAction, DataSource, DataSourceKind, Run, TargetType
from app.schemas.source_changes import ConfirmSourceChange, SourceChange, SourceReview
from app.services.audit import stage_required_audit
from app.services.clock_alignment import visible_data_source
from app.services.command_receipts import CommandContext, CommandResult
from app.services.run_data_revisions import bump_run_data_revisions
from app.services.run_status_moves import publish_run_status
from app.services.source_impact import live_metrics, sample_count, source_impact
from app.services.source_removal import put_back, refresh_frame, take_out

__all__ = ["publish_change", "stage_change"]


def _changed() -> Refusal:
    return Refusal(
        RefusalKind.CONFLICT,
        "source_review_changed",
        message="The file or run changed. Review the change again.",
    )


def stage_change(
    db: Session, workspace: UUID, source_id: UUID, change: SourceChange
) -> tuple[Run, SourceReview]:
    source = visible_data_source(db, workspace, source_id)
    _idle(db, source_id)
    run = db.scalar(
        select(Run)
        .where(Run.workspace_id == workspace, Run.id == source.run_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if run is None or (
        source.uploaded_file_id is None and source.source_kind != DataSourceKind.EVENTS
    ):
        raise NotVisible()
    if run.status == RunStatus.ARCHIVED:
        raise Refusal(RefusalKind.CONFLICT, "run_archived", message="Restore this run first.")
    db.refresh(source, with_for_update=True)
    _idle(db, source_id)
    return _change(db, run, source, change)


def _idle(db: Session, source_id: UUID) -> None:
    if active_ingestion_job(db, source_id) is not None:
        raise Refusal(
            RefusalKind.CONFLICT, "ingestion_already_active", message="Wait for import to finish."
        )


def _change(
    db: Session, run: Run, source: DataSource, change: SourceChange
) -> tuple[Run, SourceReview]:
    source_id = source.id
    restoring = change.action == "restore"
    if restoring != (source.removed_at is not None):
        raise _changed()
    before = live_metrics(db, run)
    samples = sample_count(db, run)
    if restoring:
        put_back(db, source)
    impact = source_impact(db, run, source)
    if not restoring:
        impact = impact.with_cleared_fields(*take_out(db, source))
    refresh_frame(db, run)
    impact = impact.model_copy(
        update={
            "origin_after": run.origin_ts_utc,
            "samples": abs(sample_count(db, run) - samples),
            "empty_metrics": sorted(before - live_metrics(db, run)),
        }
    )
    review = payload_digest(
        [source_id, change.model_dump(include=set(SourceChange.model_fields)), impact.model_dump()]
    )
    return run, SourceReview(impact=impact, review=review)


def publish_change(
    db: Session, ctx: CommandContext, source_id: UUID, change: ConfirmSourceChange
) -> CommandResult:
    run, review = stage_change(db, ctx.workspace_id, source_id, change)
    if review.review != change.review:
        raise _changed()
    removing = change.action == "remove"
    publish_run_status(
        db,
        run,
        ctx.audit,
        source=RunStatus.COMPLETED if removing else RunStatus.DRAFT,
        target=RunStatus.DRAFT if removing else RunStatus.COMPLETED,
    )
    (revision,) = bump_run_data_revisions(db, workspace_id=ctx.workspace_id, run_ids=[run.id])
    stage_required_audit(
        db,
        ctx=ctx.audit,
        action=AuditAction.UPDATE,
        target_type=TargetType.DATA_SOURCE,
        target_id=str(source_id),
        workspace_id=ctx.workspace_id,
        before={"removed": not removing},
        after={"run_id": str(run.id), "removed": removing, **review.impact.model_dump(mode="json")},
    )
    return CommandResult(200, "data_source", source_id, revision.data_revision, None)
