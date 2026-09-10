"""Board reads and the technician commands that author, rebind and archive a board."""

from collections.abc import Callable
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session

from app.api.command_routes import command_errors, no_store_route, preparation_errors
from app.core.authorization import (
    active_workspace,
    require_workspace_technician,
    require_workspace_viewer,
)
from app.core.commands import (
    apply_receipt_headers,
    assert_record_revision,
    require_idempotency_key,
    versioned_etag,
)
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db
from app.models.domain import Board
from app.schemas.auth import Principal
from app.schemas.boards import (
    BOARD_PAGE_MAX,
    BoardCreate,
    BoardDetail,
    BoardPage,
    BoardReceiptRead,
    BoardResultRead,
    BoardUpdate,
)
from app.services import boards as service
from app.services.audit_context import AuditContext
from app.services.command_receipts import (
    CommandContext,
    CommandRequest,
    CommandResult,
    execute_command,
)

router = APIRouter(
    route_class=no_store_route("invalid_board_request", refusals=preparation_errors)
)


def _receipt(response: Response, outcome, *, location: str | None = None) -> BoardReceiptRead:
    apply_receipt_headers(response, outcome, location=location)
    receipt = outcome.receipt
    return BoardReceiptRead(
        receipt_id=receipt.id,
        operation=receipt.operation,
        idempotency_key=receipt.idempotency_key,
        status_code=receipt.status_code,
        committed_at=receipt.committed_at,
        result=BoardResultRead(
            kind=receipt.result_kind,
            id=receipt.result_id,
            record_revision=str(receipt.result_record_revision),
        ),
    )


def _run_command(
    request: Request,
    db: Session,
    actor: Principal,
    command: CommandRequest,
    *,
    handler: Callable[[CommandContext], CommandResult],
    check_visibility: Callable[[], None],
):
    with command_errors():
        return execute_command(
            db,
            capability="artifacts",
            actor=actor,
            audit=AuditContext.from_request(request, actor),
            minimum_role="technician",
            request=command,
            check_visibility=check_visibility,
            handler=handler,
        )


def _editable(db: Session, actor: Principal, board_id: UUID) -> Board:
    """Resolve a visible, unarchived board; the revision is asserted inside the command."""
    board = service.visible_board(db, active_workspace(actor).id, board_id)
    if board.state == "archived":
        raise HTTPException(409, detail={"code": "board_archived"})
    return board


def _guarded(
    db: Session, context: CommandContext, board_id: UUID, precondition: str | None
) -> Board:
    board = service.visible_board(db, context.workspace_id, board_id, for_update=True)
    assert_record_revision("board", board.id, board.record_revision, precondition)
    if board.state == "archived":
        raise HTTPException(409, detail={"code": "board_archived"})
    return board


@router.get(
    "/boards",
    response_model=BoardPage,
    operation_id="list_boards",
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_boards(
    request: Request,
    limit: int = Query(25, ge=1, le=BOARD_PAGE_MAX),
    cursor: str | None = Query(None, max_length=512),
    state: str | None = Query(None, pattern="^(active|archived)$"),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """List this workspace's boards newest first behind a stable scoped cursor."""
    return service.read_boards(db, actor, limit=limit, cursor=cursor, state=state)


@router.post(
    "/boards",
    response_model=BoardReceiptRead,
    operation_id="create_board",
    status_code=201,
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(DATA_LIMIT)
def post_board(
    request: Request,
    response: Response,
    body: BoardCreate,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
    idempotency_key: str = Depends(require_idempotency_key),
):
    """Create a draft board and place its first items, or place nothing at all."""
    command = CommandRequest(
        operation="boards.create",
        idempotency_key=idempotency_key,
        path={},
        body=body.model_dump(mode="json"),
    )
    outcome = _run_command(
        request,
        db,
        actor,
        command,
        handler=lambda context: service.create_board_command(db, context, body),
        check_visibility=lambda: None,
    )
    return _receipt(response, outcome, location=f"/api/boards/{outcome.receipt.result_id}")


@router.get(
    "/boards/{board_id}",
    response_model=BoardDetail,
    operation_id="get_board",
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_board(
    request: Request,
    response: Response,
    board_id: UUID,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """Read one board, the evidence each item shows and the state of every citation."""
    detail = service.read_board(db, actor, board_id)
    response.headers["ETag"] = versioned_etag(
        "board", detail.board.id, detail.board.record_revision
    )
    return detail


@router.put(
    "/boards/{board_id}",
    response_model=BoardReceiptRead,
    operation_id="update_board",
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(DATA_LIMIT)
def put_board(
    request: Request,
    response: Response,
    board_id: UUID,
    body: BoardUpdate,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
    idempotency_key: str = Depends(require_idempotency_key),
    if_match: str | None = Header(None, alias="If-Match"),
):
    """Replace the board's title, arrangement, ordered items and citation pins."""
    _editable(db, actor, board_id)
    command = CommandRequest(
        operation="boards.update",
        idempotency_key=idempotency_key,
        path={"board_id": str(board_id)},
        body=body.model_dump(mode="json"),
        precondition=if_match,
    )
    outcome = _run_command(
        request,
        db,
        actor,
        command,
        handler=lambda context: service.update_board(
            db, context, _guarded(db, context, board_id, if_match), body
        ),
        check_visibility=lambda: _editable(db, actor, board_id),
    )
    return _receipt(response, outcome)


@router.post(
    "/boards/{board_id}/archive",
    response_model=BoardReceiptRead,
    operation_id="archive_board",
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(DATA_LIMIT)
def post_board_archive(
    request: Request,
    response: Response,
    board_id: UUID,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
    idempotency_key: str = Depends(require_idempotency_key),
    if_match: str | None = Header(None, alias="If-Match"),
):
    """Archive the board; every item, artifact and citation pin is preserved unchanged."""
    command = CommandRequest(
        operation="boards.archive",
        idempotency_key=idempotency_key,
        path={"board_id": str(board_id)},
        body={},
        precondition=if_match,
    )

    def archivable(context: CommandContext) -> Board:
        board = service.visible_board(db, context.workspace_id, board_id, for_update=True)
        assert_record_revision("board", board.id, board.record_revision, if_match)
        return board

    outcome = _run_command(
        request,
        db,
        actor,
        command,
        handler=lambda context: service.archive_board(db, context, archivable(context)),
        check_visibility=lambda: service.visible_board(
            db, active_workspace(actor).id, board_id
        ),
    )
    return _receipt(response, outcome)
