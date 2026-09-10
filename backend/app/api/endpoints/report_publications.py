"""Human board publication and the immutable Reports read API."""

from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from sqlalchemy.orm import Session

from app.api.command_routes import command_errors, no_store_route, preparation_errors
from app.core.authorization import (
    active_workspace,
    require_workspace_scientist,
    require_workspace_viewer,
)
from app.core.commands import require_idempotency_key, versioned_etag
from app.core.http import NO_STORE
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db
from app.schemas.auth import Principal
from app.schemas.reports import (
    PUBLICATION_PAGE_MAX,
    ReportPublicationDetail,
    ReportPublicationPage,
    ReportPublicationReceiptRead,
    ReportPublicationResultRead,
    ReportPublishRequest,
)
from app.services import report_publication as service
from app.services.audit_context import AuditContext
from app.services.boards import visible_board
from app.services.command_receipts import (
    CommandRequest,
    execute_command,
)

router = APIRouter(
    route_class=no_store_route("invalid_publication_request", refusals=preparation_errors)
)


@router.post(
    "/boards/{board_id}/publish",
    response_model=ReportPublicationReceiptRead,
    operation_id="publish_board",
    status_code=201,
    dependencies=[Depends(require_workspace_scientist)],
)
@limiter.limit(DATA_LIMIT)
def post_board_publish(
    request: Request,
    response: Response,
    board_id: UUID,
    body: ReportPublishRequest,
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
    idempotency_key: str = Depends(require_idempotency_key),
    if_match: str | None = Header(None, alias="If-Match"),
):
    """Freeze the reviewed pins of a document board as one immutable edition, or nothing."""
    service.assert_human_publisher(actor)
    with command_errors():
        outcome = execute_command(
            db,
            capability="reports",
            actor=actor,
            audit=AuditContext.from_request(request, actor),
            minimum_role="scientist",
            request=CommandRequest(
                operation="reports.publish",
                idempotency_key=idempotency_key,
                path={"board_id": str(board_id)},
                body=body.model_dump(mode="json"),
                precondition=if_match,
            ),
            check_visibility=lambda: visible_board(db, active_workspace(actor).id, board_id),
            handler=lambda context: service.publish(
                db, context, board_id=board_id, precondition=if_match, body=body
            ),
        )
    receipt = outcome.receipt
    response.status_code = receipt.status_code
    response.headers.update(NO_STORE)
    response.headers["Command-Receipt-ID"] = str(receipt.id)
    response.headers["ETag"] = versioned_etag(
        receipt.result_kind, receipt.result_id, receipt.result_record_revision
    )
    response.headers["Location"] = f"/api/report-publications/{receipt.result_id}"
    if outcome.replayed:
        response.headers["Command-Replayed"] = "true"
    return ReportPublicationReceiptRead(
        receipt_id=receipt.id,
        operation=receipt.operation,
        idempotency_key=receipt.idempotency_key,
        status_code=receipt.status_code,
        committed_at=receipt.committed_at,
        result=ReportPublicationResultRead(
            kind=receipt.result_kind,
            id=receipt.result_id,
            record_revision=str(receipt.result_record_revision),
        ),
    )


@router.get(
    "/report-publications",
    response_model=ReportPublicationPage,
    operation_id="list_report_publications",
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_report_publications(
    request: Request,
    board_id: UUID | None = Query(None),
    limit: int = Query(25, ge=1, le=PUBLICATION_PAGE_MAX),
    cursor: str | None = Query(None, max_length=512),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """List this workspace's editions newest first behind a stable scoped cursor."""
    return service.read_publications(db, actor, limit=limit, cursor=cursor, board_id=board_id)


@router.get(
    "/report-publications/{publication_id}",
    response_model=ReportPublicationDetail,
    operation_id="get_report_publication",
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_report_publication(
    request: Request,
    response: Response,
    publication_id: UUID,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """Read one edition exactly as stored, with source-newer status reported separately."""
    detail = service.read_publication(db, actor, publication_id)
    response.headers["ETag"] = versioned_etag("report_publication", detail.publication.id, 1)
    return detail
