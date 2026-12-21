"""Experiment visibility, result projections and revision headers shared by API routes."""

from collections.abc import Callable
from uuid import UUID

from fastapi import Request, Response
from sqlalchemy.orm import Session

from app.api.admission import PreparationSlot
from app.api.command_routes import command_receipt, run_prepared_command, run_scoped_command
from app.auth import active_workspace, apply_receipt_headers
from app.kernel.wire import NO_STORE, versioned_etag
from app.schemas.auth import Principal
from app.schemas.experiments import CommandReceiptRead, CommandResultRead
from app.services.analysis_plans import CaptureControl
from app.services.command_receipts import (
    CommandContext,
    CommandOutcome,
    CommandRequest,
    CommandResult,
)
from app.services.effects.retained import prepare_control_changes
from app.services.experiments import (
    check_references,
    create_experiment,
    update_experiment,
    visible_experiment,
)


def experiment_command_response(
    request: Request,
    response: Response,
    db: Session,
    actor: Principal,
    command: CommandRequest,
    experiment_id: UUID | None = None,
    *,
    handler: Callable[[CommandContext], CommandResult] | None = None,
    design_visibility: Callable[[], None] | None = None,
    minimum_role: str = "scientist",
) -> CommandReceiptRead:
    """Check experiment, reference and design visibility before executing the command."""

    def check_visibility() -> None:
        workspace_id = active_workspace(actor).id
        if experiment_id is not None:
            visible_experiment(db, workspace_id, experiment_id)
        check_references(db, workspace_id, dict(command.body))
        if design_visibility is not None:
            design_visibility()

    outcome = run_scoped_command(
        request,
        db,
        actor,
        command,
        handler=handler
        or (
            lambda context: (
                create_experiment(db, context)
                if experiment_id is None
                else update_experiment(db, context, experiment_id)
            )
        ),
        check_visibility=check_visibility,
        minimum_role=minimum_role,
        capability=None,
    )
    return experiment_receipt_response(response, outcome)


def run_design_command(
    request: Request,
    db: Session,
    actor: Principal,
    command: CommandRequest,
    slot: PreparationSlot,
    *,
    handler: Callable[[CommandContext, CaptureControl], CommandResult],
    check_visibility: Callable[[], None],
) -> CommandOutcome:
    """Prepare prior Effects evidence only for edits that change a control."""
    return run_prepared_command(
        request,
        db,
        actor,
        command,
        slot,
        prepare=lambda: prepare_control_changes(db, actor, command, slot.acquire),
        handler=handler,
        check_visibility=check_visibility,
        minimum_role="scientist",
        capability=None,
    )


def experiment_receipt_response(response: Response, outcome: CommandOutcome) -> CommandReceiptRead:
    """Render a committed experiment command receipt with its revision headers."""
    receipt = outcome.receipt
    result = CommandResultRead.model_validate(
        {
            "kind": receipt.result_kind,
            "id": receipt.result_id,
            "record_revision": str(receipt.result_record_revision),
            "context_revision": str(receipt.result_context_revision),
        }
    )
    apply_receipt_headers(
        response,
        receipt,
        replayed=outcome.replayed,
        etag=versioned_etag("experiment", result.id, int(result.record_revision)),
        location=f"/api/experiments/{result.id}" if receipt.status_code == 201 else None,
    )
    return command_receipt(receipt, CommandReceiptRead, result=result)


def experiment_read_headers(
    db: Session, actor: Principal, experiment_id: UUID, response: Response
) -> UUID:
    """Resolve a visible experiment and attach its current record revision to the response."""
    workspace_id = active_workspace(actor).id
    experiment = visible_experiment(db, workspace_id, experiment_id)
    response.headers.update(NO_STORE)
    response.headers["ETag"] = versioned_etag(
        "experiment", experiment_id, experiment.record_revision
    )
    return workspace_id
