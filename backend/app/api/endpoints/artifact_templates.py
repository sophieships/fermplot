"""Starter template discovery, bounded preview and the atomic board instantiation."""

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from app.api.command_routes import command_errors, no_store_route, preparation_errors
from app.api.admission import PreparationSlot, admitted_preparation
from app.core.auth import require_auth
from app.core.authorization import (
    require_workspace_technician,
    require_workspace_viewer,
)
from app.core.commands import apply_receipt_headers, require_idempotency_key
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db
from app.schemas.artifact_templates import (
    TemplatePreviewRead,
    TemplateRead,
    TemplateRequest,
    TemplatesRead,
)
from app.schemas.auth import Principal
from app.schemas.boards import BoardReceiptRead, BoardResultRead
from app.services.artifact_templates import (
    instantiate_template,
    named_template,
    prepare_template,
    preview_template,
    template_catalogue,
)
from app.services.audit_context import AuditContext
from app.services.command_receipts import CommandRequest, execute_command, replay_command

router = APIRouter(
    route_class=no_store_route("invalid_template_request", refusals=preparation_errors)
)


@router.get(
    "/templates",
    response_model=TemplatesRead,
    operation_id="list_templates",
    dependencies=[Depends(require_auth)],
)
@limiter.limit(DATA_LIMIT)
def get_templates(request: Request):
    """List the immutable code-owned starter templates this build ships."""
    return TemplatesRead(templates=template_catalogue())


@router.get(
    "/templates/{key}",
    response_model=TemplateRead,
    operation_id="get_template",
    dependencies=[Depends(require_auth)],
)
@limiter.limit(DATA_LIMIT)
def get_template(request: Request, key: str):
    """Read one starter template, its typed slots and the items it generates."""
    template = named_template(key)
    return next(entry for entry in template_catalogue() if entry.key == template.key)


@router.post(
    "/templates/{key}/preview",
    response_model=TemplatePreviewRead,
    operation_id="preview_template",
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def post_template_preview(
    request: Request,
    key: str,
    body: TemplateRequest,
    actor: Principal = Depends(require_workspace_viewer),
    slot: PreparationSlot = Depends(admitted_preparation),
):
    """Prepare the whole template under one aggregate budget, writing no domain row."""
    prepared = prepare_template(actor, named_template(key), body.bindings)
    slot.release()
    return preview_template(prepared)


@router.post(
    "/templates/{key}/instantiate",
    response_model=BoardReceiptRead,
    operation_id="instantiate_template",
    status_code=201,
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(DATA_LIMIT)
def post_template_instantiate(
    request: Request,
    response: Response,
    key: str,
    body: TemplateRequest,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
    idempotency_key: str = Depends(require_idempotency_key),
    slot: PreparationSlot = Depends(admitted_preparation),
):
    """Publish the complete board, its artifacts and its evidence, or publish none of it."""
    template = named_template(key)
    command = CommandRequest(
        operation="templates.instantiate",
        idempotency_key=idempotency_key,
        path={"key": key},
        body=body.model_dump(mode="json"),
    )
    with command_errors():
        outcome = replay_command(
            db,
            actor=actor,
            minimum_role="technician",
            capability="artifacts",
            request=command,
        )
        if outcome is None:
            prepared = prepare_template(actor, template, body.bindings)
            slot.release()
            outcome = execute_command(
                db,
                capability="artifacts",
                actor=actor,
                audit=AuditContext.from_request(request, actor),
                minimum_role="technician",
                request=command,
                check_visibility=lambda: None,
                handler=lambda context: instantiate_template(
                    db, context, prepared, body.bindings
                ),
            )
    apply_receipt_headers(
        response, outcome, location=f"/api/boards/{outcome.receipt.result_id}"
    )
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
