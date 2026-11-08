"""Accept, read and serve report exports; rendering belongs to the export worker.

A command is accepted only while a worker with a fresh heartbeat serves the requested
profile. Reads authorize the request's workspace and the publication it renders on every
call, and a download serves the stored bytes, so a re-download is byte-identical.
"""

from __future__ import annotations

import re
from datetime import timedelta
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, defer

from app.core.clock import clock_time
from app.core.authorization import active_workspace, workspace_not_found
from app.core.commands import assert_record_revision
from app.core.listing import keyset_page
from app.models.domain import (
    AuditAction,
    ReportExportFile,
    ReportExportRequest,
    ReportExportWorker,
    TargetType,
)
from app.schemas.auth import Principal
from app.schemas.report_exports import (
    ReportExportCreate,
    ExportState,
    ReportExportOutputRead,
    ReportExportPage,
    ReportExportRead,
)
from app.schemas.report_publication import PublicationManifest, manifest_digest
from app.services.attribution import artifact_attribution
from app.services.audit import log_event
from app.services.command_receipts import CommandContext, CommandResult
from app.services.initiating_authority import initiating_authority_fields
from app.services.publication_manifests import load_publication_manifest

WORKER_FRESH_SECONDS = 30
MEDIA_TYPES = {"html": "text/html; charset=utf-8", "pdf": "application/pdf"}
FILENAME_STEM_MAX = 60
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")


def compatible_worker_present(db: Session, renderer_profile: str) -> bool:
    """Return whether a worker serving ``renderer_profile`` heartbeat within the window."""
    fresh = clock_time() - timedelta(seconds=WORKER_FRESH_SECONDS)
    return (
        db.scalar(
            select(ReportExportWorker.service_instance_id)
            .where(
                ReportExportWorker.renderer_profile == renderer_profile,
                ReportExportWorker.heartbeat_at > fresh,
            )
            .limit(1)
        )
        is not None
    )


def visible_publication_manifest(
    db: Session, workspace_id: UUID, publication_id: UUID
) -> PublicationManifest:
    """Return the frozen manifest of a publication this workspace owns.

    Raises:
        HTTPException: The publication is hidden, foreign or absent (404).
    """
    manifest = load_publication_manifest(db, workspace_id, publication_id)
    if manifest is None or manifest.workspace_id != workspace_id:
        raise workspace_not_found()
    return manifest


def download_filename(title: str, publication_id: UUID, export_format: str) -> str:
    """Build the attachment name: a sanitized title stem, the publication prefix, the extension."""
    stem = _UNSAFE.sub("-", title).strip("-._")[:FILENAME_STEM_MAX].rstrip("-._") or "report"
    return f"{stem}-{publication_id.hex[:8]}.{export_format}"


def enqueue_export(
    db: Session,
    context: CommandContext,
    *,
    manifest: PublicationManifest,
    body: ReportExportCreate,
) -> CommandResult:
    """Record the export request and queue it for a compatible worker.

    Raises:
        PreconditionRequiredError: The publication precondition is absent.
        PreconditionFailedError: The publication precondition does not match.
        HTTPException: No worker serving the profile has a fresh heartbeat (503).
    """
    assert_record_revision(
        "report_publication", manifest.publication_id, 1, context.request.precondition
    )
    if not compatible_worker_present(db, body.renderer_profile):
        raise HTTPException(
            503,
            detail={"code": "export_unavailable", "renderer_profile": body.renderer_profile},
            headers={"Retry-After": str(WORKER_FRESH_SECONDS)},
        )
    request = ReportExportRequest(
        id=uuid4(),
        workspace_id=context.workspace_id,
        publication_id=manifest.publication_id,
        manifest_hash=manifest_digest(manifest),
        format=body.format,
        renderer_profile=body.renderer_profile,
        receipt_id=context.receipt_id,
        state="queued",
        attempt_count=0,
        control_revision=1,
        **initiating_authority_fields(context.actor),
    )
    db.add(request)
    db.flush()
    log_event(
        db,
        ctx=context.audit,
        action=AuditAction.CREATE,
        target_type=TargetType.REPORT_EXPORT,
        target_id=str(request.id),
        after={
            "publication_id": str(manifest.publication_id),
            "manifest_hash": request.manifest_hash,
            "format": body.format,
            "renderer_profile": body.renderer_profile,
        },
        workspace_id=context.workspace_id,
        idempotency_key=context.request.idempotency_key,
        strict=True,
    )
    return CommandResult(
        status_code=202,
        result_kind="report_export",
        result_id=request.id,
        record_revision=request.control_revision,
        context_revision=None,
    )


def visible_export(db: Session, workspace_id: UUID, export_id: UUID) -> ReportExportRequest:
    """Return one export request this workspace owns, or a generic not-found.

    Raises:
        HTTPException: The request is hidden, foreign or absent (404).
    """
    row = db.scalar(
        select(ReportExportRequest).where(
            ReportExportRequest.id == export_id,
            ReportExportRequest.workspace_id == workspace_id,
        )
    )
    if row is None:
        raise workspace_not_found()
    return row


def _authorized_export(db: Session, actor: Principal, export_id: UUID) -> ReportExportRequest:
    workspace_id = active_workspace(actor).id
    row = visible_export(db, workspace_id, export_id)
    visible_publication_manifest(db, workspace_id, row.publication_id)
    return row


def _output_read(file: ReportExportFile) -> ReportExportOutputRead:
    return ReportExportOutputRead(
        file_id=file.id,
        media_type=file.media_type,
        byte_length=file.byte_length,
        sha256=file.sha256,
        filename=file.filename,
        renderer_build=file.renderer_build,
        digests=dict(file.digests),
        created_at=file.created_at,
    )


def _export_read(db: Session, row: ReportExportRequest) -> ReportExportRead:
    output = None
    if row.output_id is not None:
        output = _output_read(
            db.get_one(
                ReportExportFile,
                row.output_id,
                options=[defer(ReportExportFile.content, raiseload=True)],
            )
        )
    return ReportExportRead(
        id=row.id,
        publication_id=row.publication_id,
        format=row.format,
        renderer_profile=row.renderer_profile,
        manifest_hash=row.manifest_hash,
        state=row.state,
        failure_code=row.failure_code,
        attempt_count=row.attempt_count,
        control_revision=row.control_revision,
        requester=artifact_attribution(row),
        output=output,
        created_at=row.created_at,
        finished_at=row.finished_at,
    )


def read_export(db: Session, actor: Principal, export_id: UUID) -> ReportExportRead:
    """Read one export after its workspace and its publication are authorized."""
    return _export_read(db, _authorized_export(db, actor, export_id))


def read_exports(
    db: Session,
    actor: Principal,
    publication_id: UUID,
    *,
    states: list[ExportState] | None,
    limit: int,
    cursor: str | None,
) -> ReportExportPage:
    """List one visible publication's exports newest first, optionally only in ``states``.

    Raises:
        HTTPException: The publication is hidden, foreign or absent (404).
        CursorInvalid: The cursor was minted for another listing.
    """
    workspace_id = active_workspace(actor).id
    visible_publication_manifest(db, workspace_id, publication_id)
    statement = select(ReportExportRequest).where(
        ReportExportRequest.workspace_id == workspace_id,
        ReportExportRequest.publication_id == publication_id,
    )
    if states:
        statement = statement.where(ReportExportRequest.state.in_(states))
    scope = f"report-exports:{workspace_id}:{publication_id}:{','.join(sorted(states or []))}"
    page, next_cursor = keyset_page(
        db,
        statement,
        scope=scope,
        cursor=cursor,
        limit=limit,
        moment=ReportExportRequest.created_at,
        identity=ReportExportRequest.id,
    )
    return ReportExportPage(items=[_export_read(db, row) for row in page], next_cursor=next_cursor)


def read_content(db: Session, actor: Principal, export_id: UUID) -> ReportExportFile:
    """Return the stored file of a succeeded export after authorizing it again.

    Raises:
        HTTPException: The export has no stored file yet or failed (409 ``export_not_ready``).
    """
    row = _authorized_export(db, actor, export_id)
    if row.output_id is None:
        raise HTTPException(
            409,
            detail={
                "code": "export_not_ready",
                "state": row.state,
                "failure_code": row.failure_code,
            },
        )
    return db.get_one(ReportExportFile, row.output_id)
