"""Review and publish changes to imported files."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.ingestion_queue import active_ingestion_job
from app.api.version_input import Promotion, read_version
from app.core.digests import payload_digest
from app.core.run_status import RunStatus
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.models.domain import AuditAction, DataSource, DataSourceKind, Run, TargetType
from app.schemas.source_changes import ConfirmSourceChange, SourceChange, SourceReview
from app.services.audit import stage_required_audit
from app.services.audit_context import AuditContext
from app.services.clock_alignment import visible_data_source
from app.services.command_receipts import CommandContext, CommandResult
from app.services.run_data_revisions import bump_run_data_revisions
from app.services.run_status_moves import publish_run_status
from app.services.source_impact import live_metrics, sample_count, source_impact
from app.services.source_removal import put_back, refresh_frame, take_out
from app.services.source_versions import compare_source_versions

__all__ = ["publish_change", "stage_change"]


def _newer(source: DataSource) -> Refusal:
    return Refusal(
        RefusalKind.CONFLICT,
        "newer_source_exists",
        message=f"Restore the most recent version of {source.source_name} first.",
    )


def _changed() -> Refusal:
    return Refusal(
        RefusalKind.CONFLICT,
        "source_review_changed",
        message="The file or run changed. Review the change again.",
    )


def _idle(db: Session, source_id: UUID) -> None:
    if active_ingestion_job(db, source_id) is not None:
        raise Refusal(
            RefusalKind.CONFLICT, "ingestion_already_active", message="Wait for import to finish."
        )


def stage_change(
    db: Session,
    workspace: UUID,
    source_id: UUID,
    change: SourceChange,
    audit: AuditContext,
    promotions: list[Promotion] | None = None,
) -> tuple[Run, SourceReview]:
    source = visible_data_source(db, workspace, source_id)
    if source.source_kind == DataSourceKind.EVENTS and change.action not in ("remove", "restore"):
        raise NotVisible()
    _idle(db, source_id)
    swap_id = source.replaced_by_id
    swap = visible_data_source(db, workspace, swap_id) if swap_id is not None else None
    run = db.scalar(
        select(Run)
        .where(Run.workspace_id == workspace, Run.id == source.run_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if (
        run is None
        or (source.uploaded_file_id is None and source.source_kind != DataSourceKind.EVENTS)
        or (swap is not None and swap.run_id != run.id)
    ):
        raise NotVisible()
    if run.status == RunStatus.ARCHIVED:
        raise Refusal(RefusalKind.CONFLICT, "run_archived", message="Restore this run first.")
    db.refresh(source, with_for_update=True)
    _idle(db, source_id)
    if source.replaced_by_id != swap_id:
        raise _changed()
    restoring = change.action == "restore"
    if restoring != (source.removed_at is not None):
        raise _changed()
    before = live_metrics(db, run)
    samples = sample_count(db, run)
    displaced = []
    other = run
    if restoring:
        if swap is not None:
            db.refresh(swap, with_for_update=True)
            _idle(db, swap.id)
            if swap.replaced_by_id is not None:
                raise _newer(swap)

            if swap.removed_at is None:
                metrics = live_metrics(db, other)
                total = sample_count(db, other)
                lost = source_impact(db, other, swap)
                lost = lost.with_cleared_fields(*take_out(db, swap))
                if other is not run:
                    refresh_frame(db, other)
                displaced.append(
                    lost.model_copy(
                        update={
                            "samples": total - sample_count(db, other),
                            "empty_metrics": sorted(metrics - live_metrics(db, other)),
                            "origin_after": other.origin_ts_utc,
                        }
                    )
                )
            swap.replaced_by_id = source.id
            source.replaced_by_id = None
        put_back(db, source)
    impact = source_impact(db, run, source)
    comparison = None
    if change.action in ("replace", "keep_both"):
        if change.staged_file_id is None:
            raise Refusal(
                RefusalKind.INVALID, "version_file_required", message="Choose the new file."
            )
        new = read_version(db, run, source, change.staged_file_id, audit, promotions)
        if change.action == "replace":
            source.replaced_by_id = new.id
        comparison = compare_source_versions(
            db, source, new, carry=audit if change.action == "replace" else None
        )
        stage_required_audit(
            db,
            ctx=audit,
            action=AuditAction.CREATE,
            target_type=TargetType.UPLOAD,
            target_id=str(new.uploaded_file_id),
            workspace_id=workspace,
            after={
                "data_source_id": str(new.id),
                "earlier_source_id": str(source.id),
                "action": change.action,
            },
        )
    if change.action in ("remove", "replace"):
        impact = impact.with_cleared_fields(*take_out(db, source))
    refresh_frame(db, run)
    impact = impact.model_copy(
        update={
            "origin_after": run.origin_ts_utc,
            "samples": abs(sample_count(db, run) - samples),
            "empty_metrics": sorted(before - live_metrics(db, run)),
        }
    )
    if displaced and other is run:
        displaced[0] = displaced[0].model_copy(
            update={"empty_metrics": impact.empty_metrics, "origin_after": run.origin_ts_utc}
        )
    review = payload_digest(
        [
            source_id,
            change.model_dump(include=set(SourceChange.model_fields)),
            impact.model_dump(),
            swap_id,
            [item.model_dump() for item in displaced],
            comparison.model_dump() if comparison else None,
        ]
    )
    return run, SourceReview(
        displaced=displaced, impact=impact, review=review, comparison=comparison
    )


def publish_change(
    db: Session,
    ctx: CommandContext,
    source_id: UUID,
    change: ConfirmSourceChange,
    promotions: list[Promotion],
) -> CommandResult:
    run, review = stage_change(db, ctx.workspace_id, source_id, change, ctx.audit, promotions)
    if review.review != change.review:
        raise _changed()
    removing = change.action in ("remove", "replace")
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
        before={"removed": change.action == "restore"},
        after={
            "run_id": str(run.id),
            "removed": removing,
            "action": change.action,
            "displaced": [item.model_dump(mode="json") for item in review.displaced],
            **review.impact.model_dump(mode="json"),
        },
    )
    return CommandResult(200, "data_source", source_id, revision.data_revision, None)
