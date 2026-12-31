from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from app.api.command_routes import command_receipt, no_store_route, run_scoped_command
from app.auth import (
    active_workspace,
    apply_receipt_headers,
    require_auth,
    require_idempotency_key,
    require_workspace_technician,
    require_workspace_viewer,
)
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.schemas.auth import Principal
from app.schemas.common import CommandReceiptRead
from app.schemas.notes import NoteCreate, NoteEdit, NoteRead, NoteRef, Subject
from app.services.command_receipts import CommandRequest, command_body
from app.services.notes import list_notes, require_subject, write_note

router = APIRouter(
    prefix="/notes/{subject}/{subject_id}",
    dependencies=[Depends(require_auth)],
    route_class=no_store_route("invalid_note"),
)
NoteReceipt = CommandReceiptRead[NoteRef]


@router.get("")
@limiter.limit(DATA_LIMIT)
def get_notes(
    request: Request,
    subject: Subject,
    subject_id: UUID,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> list[NoteRead]:
    workspace_id = active_workspace(actor).id
    require_subject(db, workspace_id, subject, subject_id)
    return list_notes(db, workspace_id, subject, subject_id)


def _write(
    request: Request,
    response: Response,
    subject: Subject,
    subject_id: UUID,
    db: Session,
    actor: Principal,
    key: str,
    operation: str,
    note_id: UUID | None,
    body: NoteEdit | None,
) -> NoteReceipt:
    outcome = run_scoped_command(
        request,
        db,
        actor,
        CommandRequest(
            operation=operation,
            idempotency_key=key,
            path={"subject": subject, "subject_id": str(subject_id), "note_id": str(note_id)},
            body=command_body(body) if body else {},
        ),
        handler=lambda ctx: write_note(db, ctx, subject, subject_id, note_id, body),
        check_visibility=lambda: require_subject(
            db, active_workspace(actor).id, subject, subject_id
        ),
        minimum_role="technician",
        capability=None,
    )
    assert outcome.receipt.result_id is not None
    apply_receipt_headers(response, outcome.receipt, replayed=outcome.replayed)
    return command_receipt(
        outcome.receipt, NoteReceipt, result=NoteRef(id=outcome.receipt.result_id)
    )


@router.post("")
@limiter.limit(WRITE_LIMIT)
def create_note(
    request: Request,
    response: Response,
    subject: Subject,
    subject_id: UUID,
    body: NoteCreate,
    db: Session = Depends(get_db),
    actor: Principal = Depends(require_workspace_technician),
    key: str = Depends(require_idempotency_key),
) -> NoteReceipt:
    return _write(request, response, subject, subject_id, db, actor, key, "note.create", None, body)


@router.patch("/{note_id}")
@limiter.limit(WRITE_LIMIT)
def edit_note(
    request: Request,
    response: Response,
    subject: Subject,
    subject_id: UUID,
    note_id: UUID,
    body: NoteEdit,
    db: Session = Depends(get_db),
    actor: Principal = Depends(require_workspace_technician),
    key: str = Depends(require_idempotency_key),
) -> NoteReceipt:
    return _write(
        request, response, subject, subject_id, db, actor, key, "note.edit", note_id, body
    )


@router.delete("/{note_id}")
@limiter.limit(WRITE_LIMIT)
def delete_note(
    request: Request,
    response: Response,
    subject: Subject,
    subject_id: UUID,
    note_id: UUID,
    db: Session = Depends(get_db),
    actor: Principal = Depends(require_workspace_technician),
    key: str = Depends(require_idempotency_key),
) -> NoteReceipt:
    return _write(
        request, response, subject, subject_id, db, actor, key, "note.delete", note_id, None
    )
