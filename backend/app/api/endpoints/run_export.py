"""Endpoint for bounded run export bundle downloads."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import FileResponse
from pydantic import Field
from sqlalchemy.orm import Session

from app.api.admission import demo_preparation
from app.api.bundle_response import (
    PreparedBundleResponse as _PreparedBundleResponse,
)
from app.api.bundle_response import register_prepared_bundle
from app.api.excel_download import excel_download
from app.api.refusals import TEXT, coded_refusal, refusal_responses
from app.auth import (
    active_workspace,
    parse_id_or_not_found,
    require_workspace_admin,
    require_workspace_viewer,
    scope_workspace_query,
)
from app.core.rate_limit import EXPORT_LIMIT, limiter
from app.db.database import ScientificReadUnavailable, get_db, scientific_read_session
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.kernel.roles import role_at_least
from app.kernel.wire import NO_STORE
from app.models.domain import DataSource, IngestionJob, Run, TargetType
from app.schemas.auth import Principal
from app.schemas.meeting_sheet import ComparisonWorkbook
from app.schemas.runs import RunComparisonRequest
from app.schemas.vessels import ScaleMetric
from app.services.excel import XLSX
from app.services.export_audit import record_export_audit
from app.services.run_commands import visible_run
from app.services.run_export import (
    BUNDLE_COMPONENTS,
    DEFAULT_COMPONENTS,
    BundleTooLarge,
    SourceChecksumMismatch,
    bundle_filename,
    parse_bundle_components,
    prepare_run_bundle,
)
from app.services.superseded_snapshots import (
    SupersededSnapshotError,
    verify_superseded_snapshot_file,
)

router = APIRouter()

SUPERSEDED_SNAPSHOT_MISMATCH_MESSAGE = (
    "The superseded generation snapshot is missing or failed SHA-256 verification."
)


@router.get(
    "/runs/{run_id}/export",
    response_class=FileResponse,
    dependencies=[Depends(require_workspace_viewer), Depends(demo_preparation)],
)
@limiter.limit(EXPORT_LIMIT)
def export_run_bundle(
    request: Request,
    run_id: str,
    include: str = Query(
        DEFAULT_COMPONENTS,
        description=f"Comma-separated bundle components: {', '.join(BUNDLE_COMPONENTS)}.",
    ),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> FileResponse:
    """Prepare a bounded run bundle in one snapshot, then release the database before delivery."""
    try:
        components = parse_bundle_components(include)
    except ValueError as exc:
        raise Refusal(RefusalKind.INVALID, "invalid_export_components", message=str(exc)) from exc
    scoped_run_id = parse_id_or_not_found(run_id)
    path = None
    try:
        bind = db.get_bind()
        db.close()
        with scientific_read_session(bind) as snapshot:
            run = (
                scope_workspace_query(snapshot.query(Run), Run.workspace_id, actor)
                .filter(Run.id == scoped_run_id)
                .first()
            )
            if run is None:
                raise NotVisible()
            exported_run_id = run.id
            workspace_id = run.workspace_id
            filename = bundle_filename(run)
            path = prepare_run_bundle(snapshot, actor, run, components)
            register_prepared_bundle(request, path)
        workspace = active_workspace(actor)
        delivered_components = sorted(
            component
            for component in components
            if component != "audit"
            or (actor.delegated is None and role_at_least(workspace.role, "admin"))
        )
        record_export_audit(
            bind,
            request=request,
            actor=actor,
            target_type=TargetType.RUN,
            target_id=str(exported_run_id),
            workspace_id=workspace_id,
            parameters={
                "components": delivered_components,
                "requested_components": sorted(components),
                "filename": filename,
            },
        )
    except (BundleTooLarge, ScientificReadUnavailable, SourceChecksumMismatch) as exc:
        if path is not None:
            path.unlink(missing_ok=True)
        code = (
            "run_export_too_large"
            if isinstance(exc, BundleTooLarge)
            else "source_checksum_mismatch"
            if isinstance(exc, SourceChecksumMismatch)
            else "scientific_read_unavailable"
        )
        raise Refusal(
            RefusalKind.TOO_LARGE if isinstance(exc, BundleTooLarge) else RefusalKind.UNAVAILABLE,
            code,
            headers={
                **NO_STORE,
                **({"Retry-After": "1"} if isinstance(exc, ScientificReadUnavailable) else {}),
            },
        ) from exc
    except BaseException:
        if path is not None:
            path.unlink(missing_ok=True)
        raise
    return _PreparedBundleResponse(
        path,
        media_type="application/zip",
        filename=filename,
        headers=NO_STORE,
    )


@router.get(
    "/runs/{run_id}/superseded-snapshots/{job_id}",
    response_class=FileResponse,
    responses={
        **refusal_responses(
            503,
            "The superseded generation snapshot failed integrity verification",
            coded_refusal("superseded_snapshot_checksum_mismatch", message=TEXT),
        ),
    },
    dependencies=[Depends(require_workspace_admin), Depends(demo_preparation)],
)
@limiter.limit(EXPORT_LIMIT)
def download_superseded_snapshot(
    request: Request,
    run_id: str,
    job_id: str,
    actor: Principal = Depends(require_workspace_admin),
    db: Session = Depends(get_db),
) -> FileResponse:
    """Verify and stream one immutable superseded generation snapshot for a run."""
    workspace = active_workspace(actor)
    run_uuid = parse_id_or_not_found(run_id)
    job_uuid = parse_id_or_not_found(job_id)
    run = visible_run(db, workspace.id, run_uuid)
    job = (
        db.query(IngestionJob)
        .join(DataSource, DataSource.id == IngestionJob.data_source_id)
        .filter(
            IngestionJob.id == job_uuid,
            DataSource.run_id == run.id,
            DataSource.workspace_id == workspace.id,
            IngestionJob.superseded_snapshot_storage_key.is_not(None),
        )
        .first()
    )
    if (
        job is None
        or job.superseded_snapshot_storage_key is None
        or job.superseded_snapshot_sha256 is None
    ):
        raise NotVisible()
    storage_key = job.superseded_snapshot_storage_key
    expected_sha256 = job.superseded_snapshot_sha256
    expected_bytes = job.superseded_snapshot_bytes
    row_count = job.superseded_snapshot_row_count
    snapshot_format = job.superseded_snapshot_format
    data_source_id = job.data_source_id
    run_uuid = run.id
    workspace_id = workspace.id
    bind = db.get_bind()
    db.close()

    try:
        path = verify_superseded_snapshot_file(
            storage_key,
            expected_sha256=expected_sha256,
            expected_bytes=expected_bytes,
            expected_workspace_id=workspace_id,
            expected_job_id=job_uuid,
        )
    except SupersededSnapshotError as exc:
        raise Refusal(
            RefusalKind.UNAVAILABLE,
            "superseded_snapshot_checksum_mismatch",
            message=SUPERSEDED_SNAPSHOT_MISMATCH_MESSAGE,
            headers=NO_STORE,
        ) from exc

    filename = f"superseded-{job_uuid}.jsonl.gz"
    record_export_audit(
        bind,
        request=request,
        actor=actor,
        target_type=TargetType.INGESTION_JOB,
        target_id=str(job_uuid),
        workspace_id=workspace_id,
        parameters={
            "run_id": str(run_uuid),
            "data_source_id": str(data_source_id),
            "format": snapshot_format,
            "sha256": expected_sha256,
            "bytes": expected_bytes,
            "row_count": row_count,
            "filename": filename,
        },
    )
    return FileResponse(
        path,
        media_type="application/gzip",
        filename=filename,
        headers=NO_STORE,
    )


@router.post(
    "/runs/export.xlsx",
    response_class=FileResponse,
    responses={200: {"content": {XLSX: {"schema": {"type": "string", "format": "binary"}}}}},
    dependencies=[Depends(require_workspace_viewer), Depends(demo_preparation)],
)
@limiter.limit(EXPORT_LIMIT)
def export_excel(
    request: Request,
    selection: Annotated[list[UUID], Field(min_length=1, max_length=500)]
    | RunComparisonRequest
    | ComparisonWorkbook,
    omit_scale: Annotated[list[ScaleMetric] | None, Query(max_length=5)] = None,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> FileResponse:
    if isinstance(selection, list) and len(set(selection)) != len(selection):
        raise Refusal(
            RefusalKind.INVALID, "invalid_export_selection", message="Select each run once."
        )
    if isinstance(selection, ComparisonWorkbook):
        return excel_download(
            request,
            db,
            actor,
            selection.comparison,
            meeting=selection.meeting,
            omit_scale=omit_scale,
        )
    return excel_download(request, db, actor, selection, omit_scale=omit_scale)
