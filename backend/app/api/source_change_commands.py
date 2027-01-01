"""Review and publish changes to imported files."""

from dataclasses import replace
from uuid import UUID, uuid4

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.api.ingestion_queue import active_ingestion_job
from app.api.version_input import Promotion, import_again, read_version
from app.core.digests import payload_digest
from app.core.profiled_samples import samples_interpretation
from app.core.profiled_table import profiled_interpretation
from app.core.run_status import RunStatus
from app.core.source_interpretation import stored_interpretation
from app.core.timezone import validate_iana_timezone
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.models.domain import AuditAction, DataSource, DataSourceKind, Run, TargetType, UploadedFile
from app.schemas.source_changes import ConfirmSourceChange, SourceChange, SourceImpact, SourceReview
from app.services.audit import stage_required_audit
from app.services.audit_context import AuditContext
from app.services.clock_alignment import visible_data_source
from app.services.command_receipts import CommandContext, CommandResult
from app.services.run_data_revisions import bump_run_data_revisions
from app.services.run_status_moves import publish_run_status
from app.services.source_impact import live_metrics, sample_count, source_impact
from app.services.source_profile_tables import revision_layout
from app.services.source_profiles import check_upload_revision
from app.services.source_removal import put_back, refresh_frame, take_out
from app.services.source_versions import compare_source_versions
from app.services.staged_source_files import visible_staged_file
from app.services.upload_storage import resolve_upload_path
from app.workers.ingestion import enqueue_audited_reprocess_job

__all__ = ["publish_change", "stage_change"]


ATOMIC_READING_LIMIT = 50_000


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


def _move(
    db: Session,
    source: DataSource,
    change: SourceChange,
    runs: dict[UUID, Run],
    audit: AuditContext,
    deferred: list[DataSource] | None,
) -> tuple[Run, SourceImpact]:
    name = (change.new_run_name or "").strip()
    if bool(name) == (change.destination_id is not None) or change.destination_id == source.run_id:
        raise Refusal(
            RefusalKind.INVALID,
            "move_destination_required",
            message="Choose another run or name a new one.",
        )
    if change.destination_id is not None:
        destination = runs[change.destination_id]
    else:
        destination = Run(
            workspace_id=source.workspace_id, name=name, timezone=source.interpretation_timezone
        )
        db.add(destination)
        db.flush()
        stage_required_audit(
            db,
            ctx=audit,
            action=AuditAction.CREATE,
            target_type=TargetType.RUN,
            target_id=str(destination.id),
            workspace_id=source.workspace_id,
            after={"name": name},
        )
    if source.checksum is None or source.uploaded_file_id is None:
        raise NotVisible()
    upload = db.get_one(UploadedFile, source.uploaded_file_id)
    origin = destination.origin_ts_utc
    count = sample_count(db, destination)
    new = import_again(
        db,
        destination,
        upload,
        source.checksum,
        stored_interpretation(source),
        source.source_profile_revision_id,
        audit,
        earlier=source,
        deferred=deferred,
        rules_id=source.channel_rules_revision_id,
    )
    source.replaced_by_id = new.id
    refresh_frame(db, destination)
    impact = source_impact(db, destination, new)
    return destination, impact.model_copy(
        update={
            "origin_before": origin,
            "origin_after": destination.origin_ts_utc,
            "samples": sample_count(db, destination) - count,
        }
    )


def _reread(
    db: Session,
    source: DataSource,
    run: Run,
    change: SourceChange,
    audit: AuditContext,
    deferred: list[DataSource] | None,
) -> SourceImpact:
    if source.checksum is None or source.uploaded_file_id is None:
        raise NotVisible()
    zone = change.timezone or source.interpretation_timezone
    if zone is not None:
        try:
            validate_iana_timezone(zone)
        except ValueError as exc:
            raise Refusal(RefusalKind.INVALID, "upload_timezone_invalid", message=str(exc)) from exc
    upload = db.get_one(UploadedFile, source.uploaded_file_id)
    if change.profile_revision_id is None:
        profile = replace(stored_interpretation(source), timezone=zone)
        revision = source.source_profile_revision_id
        rules = source.channel_rules_revision_id
    else:
        revision = rules = change.profile_revision_id
        if upload.file_path is None or upload.file_path == "":
            raise Refusal(RefusalKind.INVALID, "source_file_missing")
        try:
            path = resolve_upload_path(upload.file_path)
            approved = check_upload_revision(
                db, source.workspace_id, revision, source.checksum, path
            )
        except (OSError, ValueError) as exc:
            raise Refusal(RefusalKind.INVALID, "source_unreadable") from exc
        layout = revision_layout(approved)
        profile = (
            samples_interpretation(layout, zone)
            if layout.target == "samples"
            else profiled_interpretation(layout, zone)
        )
    if (
        profile.fingerprint == source.interpretation_fingerprint
        and rules == source.channel_rules_revision_id
    ):
        raise Refusal(
            RefusalKind.CONFLICT,
            "same_source_layout",
            message="Choose another layout or time zone.",
        )
    count = sample_count(db, run)
    new = import_again(
        db,
        run,
        upload,
        source.checksum,
        profile,
        revision,
        audit,
        earlier=source,
        deferred=deferred,
        rules_id=rules,
    )
    impact = source_impact(db, run, new)
    return impact.model_copy(
        update={"samples": sample_count(db, run) - count, "origin_after": run.origin_ts_utc}
    )


def _idle(db: Session, source_id: UUID) -> None:
    if active_ingestion_job(db, source_id) is not None:
        raise Refusal(
            RefusalKind.CONFLICT, "ingestion_already_active", message="Wait for import to finish."
        )


def _companions(db: Session, source: DataSource, change: SourceChange) -> list[DataSource]:
    """Resolve the transitive set of files sharing physical samples on the locked run."""
    query = select(DataSource).where(
        DataSource.workspace_id == source.workspace_id,
        DataSource.run_id == source.run_id,
        DataSource.id != source.id,
    )
    if change.action == "restore" and source.replacement_group is not None:
        query = query.where(DataSource.replacement_group == source.replacement_group)
    elif (
        change.action == "reread"
        and source.source_kind == "assay"
        and change.timezone is not None
        and change.timezone != source.interpretation_timezone
    ):
        related = db.scalars(
            text("""
            WITH RECURSIVE files(id) AS (
                SELECT CAST(:source AS uuid)
                UNION
                SELECT b.data_source_id FROM files f
                JOIN sample_imports a ON a.data_source_id=f.id
                JOIN sample_imports b ON b.sample_id=a.sample_id
            )
            SELECT id FROM files
        """),
            {"source": source.id},
        ).all()
        query = query.where(
            DataSource.id.in_(related),
            DataSource.interpretation_timezone.is_distinct_from(change.timezone),
        )
    else:
        return []
    others = list(db.scalars(query.order_by(DataSource.id).with_for_update()))
    for item in others:
        _idle(db, item.id)
        if (item.removed_at is not None) != (change.action == "restore"):
            raise _changed()
    return others


def _withdraw_companion(db: Session, run: Run, source: DataSource) -> SourceImpact:
    count = sample_count(db, run)
    impact = source_impact(db, run, source)
    impact = impact.with_cleared_fields(*take_out(db, source))
    return impact.model_copy(
        update={"samples": count - sample_count(db, run), "origin_after": run.origin_ts_utc}
    )


def stage_change(
    db: Session,
    workspace: UUID,
    source_id: UUID,
    change: SourceChange,
    audit: AuditContext,
    promotions: list[Promotion] | None = None,
    context: CommandContext | None = None,
) -> tuple[Run, SourceReview, Run | None]:
    source = visible_data_source(db, workspace, source_id)
    if source.source_kind == DataSourceKind.EVENTS and change.action not in ("remove", "restore"):
        raise NotVisible()
    _idle(db, source_id)
    swap_id = source.replaced_by_id
    swap = visible_data_source(db, workspace, swap_id) if swap_id is not None else None
    if swap is not None:
        _idle(db, swap.id)
    ids = {source.run_id}
    if swap is not None:
        ids.add(swap.run_id)
    if change.action == "move" and change.destination_id is not None:
        ids.add(change.destination_id)
    runs = {
        row.id: row
        for row in db.scalars(
            select(Run)
            .where(Run.workspace_id == workspace, Run.id.in_(ids))
            .order_by(Run.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    }
    if runs.keys() != ids or (
        source.uploaded_file_id is None and source.source_kind != DataSourceKind.EVENTS
    ):
        raise NotVisible()
    run = runs[source.run_id]
    if any(row.status == RunStatus.ARCHIVED for row in runs.values()):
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
    companions = _companions(db, source, change)
    linked = []
    revised = []
    displaced = []
    other = run
    if restoring:
        group = source.replacement_group
        for item in companions:
            if item.replaced_by_id is None:
                raise _changed()
            replacement_source = visible_data_source(db, workspace, item.replaced_by_id)
            db.refresh(replacement_source, with_for_update=True)
            _idle(db, replacement_source.id)
            if replacement_source.run_id != run.id or replacement_source.replaced_by_id is not None:
                raise _newer(replacement_source)
            if replacement_source.removed_at is None:
                displaced.append(_withdraw_companion(db, run, replacement_source))
            replacement_source.replaced_by_id = item.id
            replacement_source.replacement_group = group
            item.replaced_by_id = item.replacement_group = None
        if swap is not None:
            db.refresh(swap, with_for_update=True)
            _idle(db, swap.id)
            if swap.replaced_by_id is not None:
                raise _newer(swap)
            other = runs[swap.run_id]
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
            swap.replacement_group = group
            source.replaced_by_id = source.replacement_group = None
        samples = sample_count(db, run)
        for item in companions:
            count = sample_count(db, run)
            put_back(db, item)
            linked.append(
                source_impact(db, run, item).model_copy(
                    update={
                        "samples": sample_count(db, run) - count,
                        "origin_after": run.origin_ts_utc,
                    }
                )
            )
        put_back(db, source)
    impact = source_impact(db, run, source)
    if companions and not restoring:
        group = uuid4()
        source.replacement_group = group
        for item in companions:
            item.replacement_group = group
            linked.append(_withdraw_companion(db, run, item))
    count = impact.readings + impact.results + sum(item.readings + item.results for item in linked)
    if change.action in ("replace", "keep_both") and change.staged_file_id is not None:
        staged = visible_staged_file(db, workspace, change.staged_file_id)
        # New exports grow. Estimate their reading count at the prior export's byte density.
        previous = db.get_one(UploadedFile, source.uploaded_file_id)
        count = max(count, staged.size_bytes * max(1, count) // max(1, previous.file_size))
    queued = (
        change.action in ("move", "reread", "replace", "keep_both") and count > ATOMIC_READING_LIMIT
    )
    deferred: list[DataSource] | None = [] if queued else None
    destination = other if other is not run else None
    receiving = None
    if change.action == "move":
        destination, receiving = _move(db, source, change, runs, audit, deferred)
    comparison = None
    if change.action in ("replace", "keep_both"):
        if change.staged_file_id is None:
            raise Refusal(
                RefusalKind.INVALID, "version_file_required", message="Choose the new file."
            )
        new = read_version(db, run, source, change.staged_file_id, audit, promotions, deferred)
        if change.action == "replace":
            source.replaced_by_id = new.id
        if not queued:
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
    if change.action in ("remove", "replace", "move", "reread"):
        impact = impact.with_cleared_fields(*take_out(db, source))
    refresh_frame(db, run)
    replacement = None
    after = sample_count(db, run)
    if change.action == "reread":
        replacement = _reread(db, source, run, change, audit, deferred)
        for item in companions:
            revised.append(
                _reread(
                    db,
                    item,
                    run,
                    change.model_copy(update={"profile_revision_id": None}),
                    audit,
                    deferred,
                )
            )
        refresh_frame(db, run)
    impact = impact.model_copy(
        update={
            "origin_after": run.origin_ts_utc,
            "samples": abs(after - samples) - sum(row.samples for row in linked),
            "empty_metrics": sorted(before - live_metrics(db, run)),
        }
    )
    if displaced and other is run:
        displaced = [
            item.model_copy(
                update={"empty_metrics": impact.empty_metrics, "origin_after": run.origin_ts_utc}
            )
            for item in displaced
        ]
    if context is not None and deferred is not None:
        for candidate in deferred:
            enqueue_audited_reprocess_job(db, context, candidate)
    review = payload_digest(
        [
            source_id,
            change.model_dump(include=set(SourceChange.model_fields)),
            impact.model_dump(),
            queued,
            [item.id for item in companions],
            [item.model_dump() for item in linked],
            [item.model_dump() for item in revised],
            swap_id,
            [item.model_dump() for item in displaced],
            comparison.model_dump() if comparison else None,
            receiving.model_dump() if receiving else None,
            replacement.model_dump() if replacement else None,
        ]
    )
    return (
        run,
        SourceReview(
            queued=queued,
            linked=linked,
            revised=revised,
            displaced=displaced,
            impact=impact,
            review=review,
            comparison=comparison,
            destination=receiving,
            replacement=replacement,
        ),
        destination,
    )


def publish_change(
    db: Session,
    ctx: CommandContext,
    source_id: UUID,
    change: ConfirmSourceChange,
    promotions: list[Promotion],
) -> CommandResult:
    run, review, destination = stage_change(
        db, ctx.workspace_id, source_id, change, ctx.audit, promotions, ctx
    )
    if review.review != change.review:
        raise _changed()
    removing = change.action in ("remove", "replace", "move", "reread")
    publish_run_status(
        db,
        run,
        ctx.audit,
        source=RunStatus.COMPLETED if removing else RunStatus.DRAFT,
        target=RunStatus.DRAFT if removing else RunStatus.COMPLETED,
    )
    touched = [run.id]
    if destination is not None:
        touched.append(destination.id)
        publish_run_status(
            db,
            destination,
            ctx.audit,
            source=RunStatus.COMPLETED if change.action == "restore" else RunStatus.DRAFT,
            target=RunStatus.DRAFT if change.action == "restore" else RunStatus.COMPLETED,
        )
    revisions = {
        item.run_id: item.data_revision
        for item in bump_run_data_revisions(db, workspace_id=ctx.workspace_id, run_ids=touched)
    }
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
            "queued": review.queued,
            "destination": str(destination.id) if destination is not None else None,
            "action": change.action,
            "displaced": [item.model_dump(mode="json") for item in review.displaced],
            "linked": [item.model_dump(mode="json") for item in review.linked],
            "revised": [item.model_dump(mode="json") for item in review.revised],
            **review.impact.model_dump(mode="json"),
        },
    )
    if destination is not None:
        return CommandResult(200, "run", destination.id, revisions[destination.id], None)
    return CommandResult(200, "data_source", source_id, revisions[run.id], None)
