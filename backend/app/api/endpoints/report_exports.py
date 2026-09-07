"""Report export commands, status reads and byte-identical downloads."""

import base64
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.routing import APIRoute
from sqlalchemy.orm import Session

from app.core.authorization import (
    active_workspace,
    require_workspace_technician,
    require_workspace_viewer,
)
from app.core.commands import COMMAND_CACHE_CONTROL, require_idempotency_key, versioned_etag
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db
from app.schemas.auth import Principal
from app.schemas.report_exports import (
    ReportExportCreate,
    ReportExportRead,
    ReportExportReceiptRead,
    ReportExportResultRead,
)
from app.services import report_exports as service
from app.services.audit_context import AuditContext
from app.services.command_receipts import (
    CommandBusyError,
    CommandRequest,
    IdempotencyKeyMismatchError,
    execute_command,
)

NO_STORE = "private, no-store"


class ReportExportRoute(APIRoute):
    """Keep every export response private and unstored, including refusals."""

    def get_route_handler(self):
        """Apply no-store to results and to every error this router raises."""
        handler = super().get_route_handler()

        async def no_store(request: Request):
            try:
                response = await handler(request)
            except HTTPException as exc:
                exc.headers = {**(exc.headers or {}), "Cache-Control": NO_STORE}
                raise
            response.headers["Cache-Control"] = NO_STORE
            return response

        return no_store


router = APIRouter(route_class=ReportExportRoute)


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
):
    """Queue one HTML or PDF rendering of a frozen publication, or refuse the whole command."""
    if actor.principal_type != "user" or actor.credential_type in {"api_key", "delegated"}:
        raise HTTPException(403, detail={"code": "export_human_session_required"})
    workspace_id = active_workspace(actor).id
    manifest = service.visible_publication(db, workspace_id, publication_id)
    command = CommandRequest(
        operation="report_exports.create",
        idempotency_key=idempotency_key,
        path={"publication_id": str(publication_id)},
        body=body.model_dump(mode="json"),
    )
    try:
        outcome = execute_command(
            db,
            capability="reports",
            actor=actor,
            audit=AuditContext.from_request(request, actor),
            minimum_role="technician",
            request=command,
            check_visibility=lambda: service.visible_publication(db, workspace_id, publication_id),
            handler=lambda context: service.enqueue_export(
                db, context, manifest=manifest, body=body
            ),
        )
    except CommandBusyError as exc:
        raise HTTPException(
            409, detail={"code": "command_busy"}, headers={"Retry-After": "1"}
        ) from exc
    except IdempotencyKeyMismatchError as exc:
        raise HTTPException(409, detail={"code": "idempotency_key_mismatch"}) from exc
    receipt = outcome.receipt
    response.status_code = receipt.status_code
    response.headers["Cache-Control"] = COMMAND_CACHE_CONTROL
    response.headers["Command-Receipt-ID"] = str(receipt.id)
    response.headers["ETag"] = versioned_etag(
        receipt.result_kind, receipt.result_id, receipt.result_record_revision
    )
    response.headers["Location"] = f"/api/report-exports/{receipt.result_id}"
    if outcome.replayed:
        response.headers["Command-Replayed"] = "true"
    return ReportExportReceiptRead(
        receipt_id=receipt.id,
        operation=receipt.operation,
        idempotency_key=receipt.idempotency_key,
        status_code=receipt.status_code,
        committed_at=receipt.committed_at,
        result=ReportExportResultRead(
            kind=receipt.result_kind,
            id=receipt.result_id,
            record_revision=str(receipt.result_record_revision),
        ),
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
