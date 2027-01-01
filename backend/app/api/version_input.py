"""Read a staged export with the earlier file's approved interpretation."""

import os
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import insert, literal, select
from sqlalchemy.orm import Session

from app.api.upload_files import (
    cleanup_upload_file,
    finish_upload_accounting,
    inbox_metadata,
    remove_promoted_staged_copy,
    upload_file_exclusion,
)
from app.api.upload_sources import attach_to_existing_run, find_duplicate_datasource
from app.core.source_interpretation import SourceInterpretation, stored_interpretation
from app.kernel.refusals import CodedError, Refusal, RefusalKind
from app.models.domain import AuditAction, DataSource, MetricMapping, Run, TargetType, UploadedFile
from app.services.audit import stage_required_audit
from app.services.audit_context import AuditContext
from app.services.ingestion_failure_messages import safe_failure_message
from app.services.ingestion_pipeline import KEPT_MAPPING, IngestionPipeline
from app.services.retained_storage import fsync_directory
from app.services.source_profiles import check_upload_revision
from app.services.staged_source_files import claim_staged_file
from app.services.upload_storage import (
    build_durable_upload_path,
    resolve_upload_path,
    resolve_upload_storage_dir,
)


@dataclass
class Promotion:
    workspace_id: UUID
    id: UUID
    original: Path
    reservation_id: UUID | None
    destination: Path | None = None


@contextmanager
def promote_version(db: Session, promotions: list[Promotion]) -> Generator[None, None, None]:
    """Only the winner of a claim publishes bytes. Receipt retries need no staged file."""
    root = resolve_upload_storage_dir()
    with upload_file_exclusion(root):
        try:
            yield
        except BaseException:
            for p in promotions:
                cleanup_upload_file(p.destination, p.workspace_id, str(p.id), root)
            raise
        for p in promotions:
            if p.destination is not None and remove_promoted_staged_copy(
                p.original, p.workspace_id, str(p.id), root
            ):
                finish_upload_accounting(db, p.reservation_id, p.destination, root)


def import_again(
    db: Session,
    run: Run,
    uploaded: UploadedFile,
    checksum: str,
    interpretation: SourceInterpretation,
    revision_id: UUID | None,
    audit: AuditContext,
    *,
    earlier: DataSource,
    deferred: list[DataSource] | None,
    rules_id: UUID | None = None,
) -> DataSource:
    """Stage a fresh immutable interpretation in the caller's transaction."""
    if (
        find_duplicate_datasource(db, run, checksum, interpretation.fingerprint, earlier=earlier)
        is not None
    ):
        raise Refusal(
            RefusalKind.CONFLICT,
            "source_already_present",
            message="This file is already in the run.",
        )
    source = attach_to_existing_run(
        db,
        run=run,
        safe_name=uploaded.filename,
        uploaded_file=uploaded,
        checksum=checksum,
        workspace_id=run.workspace_id,
        source_kind=interpretation.kind,
        source_profile_revision_id=revision_id,
        interpretation=interpretation,
        source_id=uuid4(),
    )
    if rules_id is not None:
        source.channel_rules_revision_id = rules_id
        db.flush()
    if earlier.workspace_id != run.workspace_id:
        raise Refusal(RefusalKind.CONFLICT, "source_workspace_changed")
    if revision_id == earlier.source_profile_revision_id and interpretation.kind == "timeseries":
        mapping = MetricMapping.__table__
        kept = [
            c
            for c in mapping.columns
            if c.name not in {"id", "data_source_id", "created_at", "updated_at"}
        ]
        mappings = select(literal(source.id), *kept).where(
            MetricMapping.data_source_id == earlier.id, KEPT_MAPPING
        )
        if earlier.checksum != checksum:
            mappings = mappings.where(MetricMapping.column_layout.is_not(None))
        db.execute(
            insert(mapping).from_select(["data_source_id", *(col.name for col in kept)], mappings)
        )
    stage_required_audit(
        db,
        ctx=audit,
        action=AuditAction.CREATE,
        target_type=TargetType.DATA_SOURCE,
        target_id=str(source.id),
        workspace_id=run.workspace_id,
        after={
            "run_id": str(run.id),
            "file_id": str(uploaded.id),
            "interpretation": interpretation.fingerprint,
        },
    )
    if earlier.removed_at is not None:
        # An inline reread publishes its origin before returning to the change command.
        earlier.replaced_by_id = source.id
        db.flush()
    if deferred is not None:
        deferred.append(source)
        return source
    try:
        job = IngestionPipeline(db).reprocess(
            str(source.id), audit.actor_name, ctx=audit, workspace_id=run.workspace_id
        )
    except CodedError as exc:
        raise Refusal(
            RefusalKind.CONFLICT if exc.code == "source_layout_changed" else RefusalKind.INVALID,
            exc.code,
            message=safe_failure_message(exc.code, exc.context),
        ) from exc
    except (ValueError, OSError) as exc:
        raise Refusal(
            RefusalKind.INVALID,
            "source_unreadable",
            message="Cannot read this file. Check the layout and original upload.",
        ) from exc
    if job.status != "completed":
        raise Refusal(
            RefusalKind.INVALID,
            "source_empty",
            message="No readings imported. Check the selected layout.",
        )
    return source


def read_version(
    db: Session,
    run: Run,
    old: DataSource,
    file_id: UUID,
    audit: AuditContext,
    promotions: list[Promotion] | None,
    deferred: list[DataSource] | None,
) -> DataSource:
    staged = claim_staged_file(db, run.workspace_id, file_id)
    assert staged is not None
    if old.source_kind != "timeseries":
        raise Refusal(
            RefusalKind.INVALID,
            "version_requires_timeseries",
            message="Choose a time series export.",
        )
    original = resolve_upload_path(staged.file_path)
    if old.source_profile_revision_id is not None:
        check_upload_revision(
            db, run.workspace_id, old.source_profile_revision_id, staged.sha256, original
        )
    profile = stored_interpretation(old)
    upload = UploadedFile(
        id=file_id,
        workspace_id=run.workspace_id,
        filename=staged.original_name,
        file_path=staged.file_path,
        file_size=staged.size_bytes,
        status="completed",
        upload_metadata={
            **inbox_metadata(staged),
            "interpretation": profile.as_dict(),
            "file_kind": profile.kind,
            "timezone": profile.timezone,
        },
    )
    db.add(upload)
    db.flush()
    if promotions is not None:
        root = resolve_upload_storage_dir()
        publication = Promotion(run.workspace_id, file_id, original, staged.reservation_id)
        promotions.append(publication)
        # Keep the reservation's staged copy until the receipt commits. A hard link
        # leaves it available for a retry after rollback without a second volume charge.
        target = build_durable_upload_path(str(file_id), staged.original_name, storage_root=root)
        os.link(original, target)
        publication.destination = target
        fsync_directory(target.parent)
        fsync_directory(root)
        upload.file_path = target.relative_to(root).as_posix()
        db.delete(staged)
        db.flush()
    return import_again(
        db,
        run,
        upload,
        staged.sha256,
        profile,
        old.source_profile_revision_id,
        audit,
        earlier=old,
        deferred=deferred,
        rules_id=old.channel_rules_revision_id,
    )
