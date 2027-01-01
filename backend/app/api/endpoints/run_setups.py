"""Workspace run setup previews and draft creation."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from app.api.admission import get_scientific_db
from app.api.command_routes import run_command, run_scoped_command, versioned_command_response
from app.api.refusals import TEXT, coded_refusal, refusal_responses, validation_responses
from app.auth import (
    active_workspace,
    require_idempotency_key,
    require_workspace_scientist,
    require_workspace_viewer,
)
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.kernel.wire import NO_STORE
from app.models.domain import AuditAction, AuditLog, TargetType
from app.schemas.auth import Principal
from app.schemas.common import Digest
from app.schemas.run_setups import (
    SetupPreview,
    StartRuns,
    StartRunsReceipt,
    TemplateReceipt,
    TemplateResult,
    TemplateSave,
)
from app.services import run_setups
from app.services.command_receipts import CommandRequest, command_body

router = APIRouter()
_Viewer = Annotated[Principal, Depends(require_workspace_viewer)]
_Scientist = Annotated[Principal, Depends(require_workspace_scientist)]
_Db = Annotated[Session, Depends(get_db)]
_Read = Annotated[Session, Depends(get_scientific_db, scope="function")]
_Key = Annotated[str, Depends(require_idempotency_key)]
_CONFLICT = coded_refusal(run_setups.SETUP_CHANGED, message=TEXT)
_INVALID = coded_refusal("run_strain_without_organism", message=TEXT)


@router.get("/runs/{run_id}/setup")
@limiter.limit(DATA_LIMIT)
def preview_run_setup(
    request: Request, response: Response, run_id: UUID, actor: _Viewer, db: _Read
) -> SetupPreview:
    response.headers.update(NO_STORE)
    return run_setups.preview_run(db, active_workspace(actor).id, run_id)


@router.get("/run-templates")
@limiter.limit(DATA_LIMIT)
def list_run_templates(
    request: Request, response: Response, actor: _Viewer, db: _Read
) -> list[SetupPreview]:
    response.headers.update(NO_STORE)
    return run_setups.templates(db, active_workspace(actor).id)


@router.post(
    "/run-templates",
    responses={
        201: {"model": TemplateReceipt, "description": "Template created"},
        **refusal_responses(
            409,
            "Review the setup or name",
            _CONFLICT,
            coded_refusal(run_setups.NAME_TAKEN, message=TEXT),
        ),
        **validation_responses(_INVALID),
    },
)
@limiter.limit(WRITE_LIMIT)
def save_run_template(
    request: Request, response: Response, body: TemplateSave, actor: _Scientist, db: _Db, key: _Key
) -> TemplateReceipt:
    """Create from a run or edit the reviewed template revision."""
    outcome = run_scoped_command(
        request,
        db,
        actor,
        CommandRequest(
            operation="run_template.save", idempotency_key=key, path={}, body=command_body(body)
        ),
        handler=lambda ctx: run_setups.save_template(db, ctx, body),
        check_visibility=lambda: run_setups.visible_source(
            db, active_workspace(actor).id, body.source.kind, body.source.id
        ),
        minimum_role="scientist",
        capability=None,
    )
    return versioned_command_response(response, outcome, TemplateReceipt, TemplateResult)


@router.delete(
    "/run-templates/{template_id}",
    responses=refusal_responses(409, "Review the setup", _CONFLICT),
)
@limiter.limit(WRITE_LIMIT)
def delete_run_template(
    request: Request,
    response: Response,
    template_id: UUID,
    digest: Digest,
    actor: _Scientist,
    db: _Db,
    key: _Key,
) -> TemplateReceipt:
    """Remove a reviewed template while retaining each run's setup and provenance."""
    outcome = run_scoped_command(
        request,
        db,
        actor,
        CommandRequest(
            operation="run_template.delete",
            idempotency_key=key,
            path={"template_id": str(template_id)},
            body={"digest": digest},
        ),
        handler=lambda ctx: run_setups.delete_template(db, ctx, template_id, digest),
        # The handler checks visibility on first use. A replay has only the scoped receipt.
        check_visibility=lambda: None,
        minimum_role="scientist",
        capability=None,
    )
    return versioned_command_response(response, outcome, TemplateReceipt, TemplateResult)


@router.post(
    "/runs",
    status_code=201,
    responses={
        **refusal_responses(
            409,
            "Review the setup",
            _CONFLICT,
            coded_refusal(run_setups.RUN_NAME_TAKEN, message=TEXT),
            coded_refusal("experiment_not_editable"),
            coded_refusal("experiment_capacity_exceeded"),
            coded_refusal("unit_bound"),
            coded_refusal("unit_retired"),
            coded_refusal("design_validation_failed"),
            coded_refusal("confirmation_already_bound"),
            coded_refusal("confirmation_response_changed"),
            coded_refusal("confirmation_requires_fresh_run"),
        ),
        **refusal_responses(
            412,
            "The experiment revision has changed",
            coded_refusal("precondition_failed", current_record_revision=TEXT, etag=TEXT),
        ),
        **validation_responses(
            _INVALID,
            coded_refusal("solution_invalid", message=TEXT, field=TEXT),
            coded_refusal("organism_unknown", message=TEXT, organism_code=TEXT),
            coded_refusal("organism_inactive", message=TEXT, organism_code=TEXT),
            coded_refusal("operation_mode_unavailable", code_value=TEXT),
        ),
    },
)
@limiter.limit(WRITE_LIMIT)
def start_runs(
    request: Request, response: Response, body: StartRuns, actor: _Scientist, db: _Db, key: _Key
) -> StartRunsReceipt:
    """Create and optionally assign all drafts atomically. Return IDs in draft order."""
    if body.source:
        target = ("source_id", body.source.id)
    else:
        assert body.experiment
        target = ("experiment_id", body.experiment.id)
    receipt = run_command(
        request,
        response,
        db,
        actor,
        key,
        operation="run.start",
        target=target,
        minimum_role="scientist",
        visible=lambda session, workspace_id, _: run_setups.check_start_visibility(
            session, workspace_id, body
        ),
        body=command_body(body, partial=True),
        handler=lambda ctx, _: run_setups.start_runs(db, ctx, body),
    )
    ids = (
        db.query(AuditLog.target_id)
        .filter(
            AuditLog.workspace_id == active_workspace(actor).id,
            AuditLog.receipt_id == receipt.receipt_id,
            AuditLog.target_type == TargetType.RUN,
            AuditLog.action == AuditAction.CREATE,
        )
        .order_by(AuditLog.id)
    )
    return StartRunsReceipt.model_validate(
        {**receipt.model_dump(), "run_ids": [row[0] for row in ids]}
    )
