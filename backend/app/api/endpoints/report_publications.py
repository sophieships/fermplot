"""Human board publication and the immutable Reports read API."""

import re
from contextlib import contextmanager
from collections.abc import Iterator
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session

from app.api.no_store import NoStoreRoute
from app.core.authorization import require_workspace_scientist, require_workspace_viewer
from app.core.commands import COMMAND_CACHE_CONTROL, require_idempotency_key, versioned_etag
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
from app.services.command_receipts import (
    CommandBusyError,
    CommandRequest,
    IdempotencyKeyMismatchError,
    PreconditionFailedError,
    PreconditionRequiredError,
    execute_command,
)

router = APIRouter(route_class=NoStoreRoute)
_BOARD_PRECONDITION = re.compile(r'^"board:([0-9a-f-]{36}):([1-9][0-9]*)"$')


@contextmanager
def _command_errors() -> Iterator[None]:
    """Translate typed command outcomes into their stable HTTP responses."""
    try:
        yield
    except CommandBusyError as exc:
        raise HTTPException(
            409, detail={"code": "command_busy"}, headers={"Retry-After": "1"}
        ) from exc
    except IdempotencyKeyMismatchError as exc:
        raise HTTPException(409, detail={"code": "idempotency_key_mismatch"}) from exc
    except PreconditionRequiredError as exc:
        raise HTTPException(428, detail={"code": "precondition_required"}) from exc
    except PreconditionFailedError as exc:
        raise HTTPException(
            412,
            detail={
                "code": "precondition_failed",
                "current_record_revision": str(exc.current_record_revision),
                "etag": exc.etag,
            },
        ) from exc


def board_revision_from_precondition(board_id: UUID, precondition: str | None) -> int:
    """Return the board revision an ``If-Match`` of ``"board:<id>:<revision>"`` asserts.

    Until the boards revision lands there is no board row to compare against, so the
    asserted revision is recorded with the edition rather than checked live.

    Raises:
        PreconditionRequiredError: ``If-Match`` was absent.
        HTTPException: ``If-Match`` did not name this board's revision (412).
    """
    if precondition is None:
        raise PreconditionRequiredError()
    match = _BOARD_PRECONDITION.match(precondition)
    if match is None or match.group(1) != str(board_id):
        raise HTTPException(412, detail={"code": "precondition_failed"})
    return int(match.group(2))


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
    with _command_errors():
        board_revision = board_revision_from_precondition(board_id, if_match)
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
            check_visibility=lambda: None,
            handler=lambda context: service.publish(
                db, context, board_id=board_id, board_revision=board_revision, body=body
            ),
        )
    receipt = outcome.receipt
    response.status_code = receipt.status_code
    response.headers["Cache-Control"] = COMMAND_CACHE_CONTROL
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
