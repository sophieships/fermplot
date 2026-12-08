"""Starter template discovery, bounded preview and the atomic board instantiation."""

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from app.api.admission import PreparationSlot, admitted_preparation
from app.api.command_routes import no_store_route, run_prepared_command, versioned_command_response
from app.api.refusals import coded_refusal, refusal_responses
from app.core.auth import require_auth
from app.core.authorization import (
    require_workspace_technician,
    require_workspace_viewer,
)
from app.core.commands import require_idempotency_key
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
from app.services.artifact_templates import prepare_template
from app.services.command_receipts import CommandRequest
from app.services.starter_templates import named_template, template_catalogue
from app.services.template_instantiation import instantiate_template, preview_template

router = APIRouter(route_class=no_store_route("invalid_template_request"))


@router.get(
    "/templates",
    response_model=TemplatesRead,
    operation_id="list_templates",
    dependencies=[Depends(require_auth)],
)
@limiter.limit(DATA_LIMIT)
def get_templates(request: Request) -> TemplatesRead:
    """List the immutable code-owned starter templates this build ships."""
    return TemplatesRead(templates=template_catalogue())


@router.get(
    "/templates/{key}",
    response_model=TemplateRead,
    operation_id="get_template",
    responses=refusal_responses(404, "No such template", coded_refusal("not_found")),
    dependencies=[Depends(require_auth)],
)
@limiter.limit(DATA_LIMIT)
def get_template(request: Request, key: str) -> TemplateRead:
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
    db: Session = Depends(get_db),
) -> TemplatePreviewRead:
    """Prepare the whole template under one aggregate budget, writing no domain row."""
    db.close()  # Authorization leaves a transaction open on the request session.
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
) -> BoardReceiptRead:
    """Publish the complete board, its artifacts and its evidence, or publish none of it."""
    template = named_template(key)
    command = CommandRequest(
        operation="templates.instantiate",
        idempotency_key=idempotency_key,
        path={"key": key},
        body=body.model_dump(mode="json"),
    )
    outcome = run_prepared_command(
        request,
        db,
        actor,
        command,
        slot,
        prepare=lambda: prepare_template(actor, template, body.bindings),
        handler=lambda context, prepared: instantiate_template(
            db, context, prepared, body.bindings
        ),
        check_visibility=lambda: None,
        minimum_role="technician",
        capability="artifacts",
    )
    return versioned_command_response(
        response,
        outcome,
        BoardReceiptRead,
        BoardResultRead,
        location=f"/api/boards/{outcome.receipt.result_id}",
    )
