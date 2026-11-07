"""Report export commands, status reads and byte-identical downloads."""

import base64
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session

from app.api.command_routes import no_store_route, run_scoped_command, versioned_command_response
from app.core.authorization import (
    active_workspace,
    require_workspace_technician,
    require_workspace_viewer,
)
from app.core.commands import require_idempotency_key
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db
from app.schemas.auth import Principal
from app.schemas.report_exports import (
    EXPORT_PAGE_MAX,
    ExportState,
    ReportExportCreate,
    ReportExportPage,
    ReportExportRead,
    ReportExportReceiptRead,
    ReportExportResultRead,
)
from app.services import report_exports as service
from app.services.command_receipts import CommandRequest


router = APIRouter(route_class=no_store_route(None))


@router.post(
    "/report-publications/{publication_id}/exports",
    response_model=ReportExportReceiptRead,
    operation_id="create_report_export",
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(DATA_LIMIT)
def post_report_export(
    request: Request,
    response: Response,
    publication_id: UUID,
    body: ReportExportCreate,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
    idempotency_key: str = Depends(require_idempotency_key),
    if_match: str | None = Header(None, alias="If-Match"),
):
    """Queue one HTML or PDF rendering of a frozen publication, or refuse the whole command."""
    if actor.principal_type != "user" or actor.credential_type in {"api_key", "delegated"}:
        raise HTTPException(403, detail={"code": "export_human_session_required"})
    workspace_id = active_workspace(actor).id
    manifest = service.visible_publication_manifest(db, workspace_id, publication_id)
    command = CommandRequest(
        operation="report_exports.create",
        idempotency_key=idempotency_key,
        path={"publication_id": str(publication_id)},
        body=body.model_dump(mode="json"),
        precondition=if_match,
    )
    outcome = run_scoped_command(
        request,
        db,
        actor,
        command,
        handler=lambda context: service.enqueue_export(db, context, manifest=manifest, body=body),
        check_visibility=lambda: service.visible_publication_manifest(
            db, workspace_id, publication_id
        ),
        minimum_role="technician",
        capability="reports",
    )
    return versioned_command_response(
        response, outcome, ReportExportReceiptRead, ReportExportResultRead,
        location=f"/api/report-exports/{outcome.receipt.result_id}",
    )


@router.get(
    "/report-publications/{publication_id}/exports",
    response_model=ReportExportPage,
    operation_id="list_report_exports",
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def list_report_exports(
    request: Request,
    publication_id: UUID,
    state: list[ExportState] | None = Query(None),
    limit: int = Query(25, ge=1, le=EXPORT_PAGE_MAX),
    cursor: str | None = Query(None, max_length=512),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """List one visible publication's exports newest first, optionally only in some states."""
    return service.read_exports(
        db, actor, publication_id, states=state, limit=limit, cursor=cursor
    )


@router.get(
    "/report-exports/{export_id}",
    response_model=ReportExportRead,
    operation_id="get_report_export",
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_report_export(
    request: Request,
    export_id: UUID,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """Read one export's state after its workspace and publication are authorized."""
    return service.read_export(db, actor, export_id)


@router.get(
    "/report-exports/{export_id}/content",
    operation_id="get_report_export_content",
    dependencies=[Depends(require_workspace_viewer)],
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}, "text/html": {}}}},
)
@limiter.limit(DATA_LIMIT)
def get_report_export_content(
    request: Request,
    export_id: UUID,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """Serve the stored bytes of a succeeded export; every download is authorized again."""
    file = service.read_content(db, actor, export_id)
    return Response(
        content=bytes(file.content),
        media_type=file.media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{file.filename}"',
            "Content-Length": str(file.byte_length),
            "ETag": f'"{file.sha256}"',
            "Repr-Digest": f"sha-256=:{base64.b64encode(bytes.fromhex(file.sha256)).decode()}:",
            "X-Content-Type-Options": "nosniff",
        },
    )
