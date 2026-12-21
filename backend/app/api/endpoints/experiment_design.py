"""Bounded snapshot reads and atomic commands for authored experiment designs."""

from collections.abc import Callable
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api.admission import PreparationSlot, deferred_preparation_slot, get_scientific_db
from app.api.command_routes import batch_validation_route
from app.api.experiment_commands import (
    experiment_read_headers,
    experiment_receipt_response,
    run_design_command,
)
from app.api.refusals import TEXT, coded_validation_responses
from app.auth import (
    active_workspace,
    get_authorization_context,
    optional_idempotency_key,
    require_idempotency_key,
    require_workspace_scientist,
    require_workspace_viewer,
)
from app.core.listing import Offset
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import (
    ConditionAssignment,
    ExperimentDesignUnit,
    FactorDefinition,
    FactorDefinitionVersion,
)
from app.schemas.auth import Principal
from app.schemas.experiment_design import (
    ConditionBatch,
    ConditionKindInput,
    ConditionListResponse,
    ConditionRead,
    FactorBatch,
    FactorListResponse,
    FactorRead,
    FactorVersionRead,
    PlannedUnitRead,
    TreatmentListResponse,
    UnitBatch,
    UnitListResponse,
)
from app.schemas.experiments import CommandReceiptRead
from app.services.analysis_plans import CaptureControl
from app.services.command_receipts import CommandContext, CommandRequest, CommandResult
from app.services.experiment_conditions import current_condition_assignment, edit_conditions
from app.services.experiment_design import (
    check_design_visibility,
    edit_factors,
    edit_units,
)
from app.services.experiment_membership import confirmation_bindings
from app.services.experiment_treatments import resolve_treatments

router = APIRouter(route_class=batch_validation_route())


@router.get(
    "/experiments/{experiment_id}/treatments",
    response_model=TreatmentListResponse,
    operation_id="list_experiment_treatments",
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_treatments(
    request: Request,
    response: Response,
    experiment_id: UUID,
    limit: int = Query(50, ge=1, le=200),
    offset: Offset = 0,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> TreatmentListResponse:
    """List the experiment's treatments and their run membership."""
    workspace_id = experiment_read_headers(db, actor, experiment_id, response)
    treatments = resolve_treatments(db, experiment_id, workspace_id=workspace_id)
    return TreatmentListResponse(
        treatments=treatments[offset : offset + limit],
        total=len(treatments),
        limit=limit,
        offset=offset,
    )


def _factor_visibility(
    experiment_id: UUID,
    body: FactorBatch,
    actor: Principal = Depends(get_authorization_context),
    db: Session = Depends(get_db),
) -> None:
    check_design_visibility(
        db,
        active_workspace(actor).id,
        experiment_id,
        body.model_dump(mode="json", exclude_unset=True),
    )


def _unit_visibility(
    experiment_id: UUID,
    body: UnitBatch,
    actor: Principal = Depends(get_authorization_context),
    db: Session = Depends(get_db),
) -> None:
    check_design_visibility(
        db,
        active_workspace(actor).id,
        experiment_id,
        body.model_dump(mode="json", exclude_unset=True),
    )


def _condition_visibility(
    experiment_id: UUID,
    body: ConditionBatch,
    actor: Principal = Depends(get_authorization_context),
    db: Session = Depends(get_db),
) -> None:
    check_design_visibility(
        db,
        active_workspace(actor).id,
        experiment_id,
        body.model_dump(mode="json", exclude_unset=True),
    )


def _edit_response(
    request: Request,
    response: Response,
    db: Session,
    actor: Principal,
    experiment_id: UUID,
    body: FactorBatch | UnitBatch | ConditionBatch,
    key: str | None,
    if_match: str | None,
    operation: str,
    handler: Callable[[Session, CommandContext, UUID, CaptureControl], CommandResult],
    slot: PreparationSlot,
) -> CommandReceiptRead:
    values = body.model_dump(mode="json", exclude_unset=True)
    outcome = run_design_command(
        request,
        db,
        actor,
        CommandRequest(
            operation=operation,
            idempotency_key=key,
            path={"experiment_id": str(experiment_id)},
            body=values,
            precondition=if_match,
        ),
        slot,
        handler=lambda context, capture: handler(db, context, experiment_id, capture),
        check_visibility=lambda: check_design_visibility(
            db, active_workspace(actor).id, experiment_id, values
        ),
    )
    return experiment_receipt_response(response, outcome)


@router.put(
    "/experiments/{experiment_id}/factors",
    response_model=CommandReceiptRead,
    operation_id="edit_experiment_factors",
    dependencies=[Depends(_factor_visibility), Depends(require_workspace_scientist)],
)
@limiter.limit(DATA_LIMIT)
def put_factors(
    request: Request,
    response: Response,
    experiment_id: UUID,
    body: FactorBatch,
    key: str = Depends(require_idempotency_key),
    if_match: str | None = Header(None, alias="If-Match"),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
    slot: PreparationSlot = Depends(deferred_preparation_slot),
) -> CommandReceiptRead:
    """Apply an atomic batch of immutable factor definitions and retirements."""
    return _edit_response(
        request,
        response,
        db,
        actor,
        experiment_id,
        body,
        key,
        if_match,
        "experiment.factors.edit",
        edit_factors,
        slot,
    )


@router.put(
    "/experiments/{experiment_id}/design-units",
    response_model=CommandReceiptRead,
    operation_id="edit_experiment_design_units",
    dependencies=[Depends(_unit_visibility), Depends(require_workspace_scientist)],
)
@limiter.limit(DATA_LIMIT)
def put_units(
    request: Request,
    response: Response,
    experiment_id: UUID,
    body: UnitBatch,
    key: str = Depends(require_idempotency_key),
    if_match: str | None = Header(None, alias="If-Match"),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
    slot: PreparationSlot = Depends(deferred_preparation_slot),
) -> CommandReceiptRead:
    """Create, edit or retire explicitly classified planned slots."""
    return _edit_response(
        request,
        response,
        db,
        actor,
        experiment_id,
        body,
        key,
        if_match,
        "experiment.units.edit",
        edit_units,
        slot,
    )


@router.put(
    "/experiments/{experiment_id}/conditions",
    response_model=CommandReceiptRead,
    operation_id="edit_experiment_conditions",
    dependencies=[Depends(_condition_visibility), Depends(require_workspace_scientist)],
)
@limiter.limit(DATA_LIMIT)
def put_conditions(
    request: Request,
    response: Response,
    experiment_id: UUID,
    body: ConditionBatch,
    key: str | None = Depends(optional_idempotency_key),
    if_match: str | None = Header(None, alias="If-Match"),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
    slot: PreparationSlot = Depends(deferred_preparation_slot),
) -> CommandReceiptRead:
    """Author planned or recorded values while retaining superseded assignments."""
    return _edit_response(
        request,
        response,
        db,
        actor,
        experiment_id,
        body,
        key,
        if_match,
        "experiment.conditions.edit",
        edit_conditions,
        slot,
    )


@router.get(
    "/experiments/{experiment_id}/factors",
    response_model=FactorListResponse,
    operation_id="list_experiment_factors",
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_factors(
    request: Request,
    response: Response,
    experiment_id: UUID,
    include_retired: bool = False,
    limit: int = Query(50, ge=1, le=200),
    offset: Offset = 0,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> FactorListResponse:
    """Read one bounded snapshot of stable factors and their latest versions."""
    workspace_id = experiment_read_headers(db, actor, experiment_id, response)
    latest = (
        db.query(func.max(FactorDefinitionVersion.version))
        .filter(FactorDefinitionVersion.factor_id == FactorDefinition.id)
        .correlate(FactorDefinition)
        .scalar_subquery()
    )
    query = (
        db.query(FactorDefinition, FactorDefinitionVersion)
        .join(
            FactorDefinitionVersion,
            (FactorDefinitionVersion.factor_id == FactorDefinition.id)
            & (FactorDefinitionVersion.version == latest),
        )
        .filter(
            FactorDefinition.workspace_id == workspace_id,
            FactorDefinition.experiment_id == experiment_id,
        )
    )
    if not include_retired:
        query = query.filter(FactorDefinition.retired_at.is_(None))
    total = query.count()
    rows = (
        query.order_by(FactorDefinition.position, FactorDefinition.id)
        .offset(offset)
        .limit(limit)
        .all()
    )
    return FactorListResponse(
        factors=[
            FactorRead(
                id=row.id,
                name=row.name,
                kind=row.kind,
                position=row.position,
                retired_at=row.retired_at,
                active_version=FactorVersionRead.model_validate(version),
            )
            for row, version in rows
        ],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/experiments/{experiment_id}/design-units",
    response_model=UnitListResponse,
    operation_id="list_experiment_design_units",
    responses=coded_validation_responses("unit_filter_conflict", message=TEXT),
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_units(
    request: Request,
    response: Response,
    experiment_id: UUID,
    unit_id: UUID | None = None,
    unit_ids: list[UUID] | None = Query(None, min_length=1, max_length=200),
    include_retired: bool = False,
    limit: int = Query(50, ge=1, le=200),
    offset: Offset = 0,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> UnitListResponse:
    """Read a bounded snapshot of planned units with explicit scientific roles."""
    workspace_id = experiment_read_headers(db, actor, experiment_id, response)
    if unit_id is not None and unit_ids is not None:
        raise Refusal(
            RefusalKind.INVALID,
            "unit_filter_conflict",
            message="Use either unit_id or unit_ids to filter units.",
        )
    query = db.query(ExperimentDesignUnit).filter(
        ExperimentDesignUnit.workspace_id == workspace_id,
        ExperimentDesignUnit.experiment_id == experiment_id,
    )
    if unit_id is not None:
        query = query.filter(ExperimentDesignUnit.id == unit_id)
    if unit_ids is not None:
        query = query.filter(ExperimentDesignUnit.id.in_(unit_ids))
    if not include_retired:
        query = query.filter(ExperimentDesignUnit.retired_at.is_(None))
    total = query.count()
    rows = (
        query.order_by(ExperimentDesignUnit.position, ExperimentDesignUnit.id)
        .offset(offset)
        .limit(limit)
        .all()
    )
    checks = confirmation_bindings(
        db, workspace_id, [row.id for row in rows if row.design_role == "validation"]
    )
    units = []
    for row in rows:
        unit = PlannedUnitRead.model_validate(row)
        if check := checks.get(unit.id):
            state = (
                "bound"
                if unit.current_run_id
                else "closed"
                if check.refusal is not None or unit.retired_at
                else "awaiting_run"
            )
            unit = unit.model_copy(update={"confirmation_status": state})
        units.append(unit)
    return UnitListResponse(units=units, total=total, limit=limit, offset=offset)


@router.get(
    "/experiments/{experiment_id}/conditions",
    response_model=ConditionListResponse,
    operation_id="list_experiment_conditions",
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_conditions(
    request: Request,
    response: Response,
    experiment_id: UUID,
    kind: ConditionKindInput | None = None,
    unit_id: UUID | None = None,
    factor_id: UUID | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: Offset = 0,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> ConditionListResponse:
    """Read current assignments with their pinned immutable definitions."""
    workspace_id = experiment_read_headers(db, actor, experiment_id, response)
    check_design_visibility(
        db,
        workspace_id,
        experiment_id,
        {
            "units": [{"id": str(unit_id)}] if unit_id else [],
            "factors": [{"id": str(factor_id)}] if factor_id else [],
        },
    )
    query = (
        db.query(ConditionAssignment, FactorDefinitionVersion)
        .join(
            FactorDefinitionVersion,
            FactorDefinitionVersion.id == ConditionAssignment.factor_version_id,
        )
        .filter(
            ConditionAssignment.workspace_id == workspace_id,
            ConditionAssignment.experiment_id == experiment_id,
            current_condition_assignment(),
        )
    )
    if kind is not None:
        query = query.filter(ConditionAssignment.kind == kind)
    if unit_id is not None:
        query = query.filter(ConditionAssignment.unit_id == unit_id)
    if factor_id is not None:
        query = query.filter(ConditionAssignment.factor_id == factor_id)
    total = query.count()
    rows = (
        query.order_by(
            ConditionAssignment.unit_id, ConditionAssignment.factor_id, ConditionAssignment.kind
        )
        .offset(offset)
        .limit(limit)
        .all()
    )
    return ConditionListResponse(
        assignments=[
            ConditionRead(
                id=row.id,
                unit_id=row.unit_id,
                binding_id=row.binding_id,
                factor_id=row.factor_id,
                kind=row.kind,
                value_numeric=(
                    format(row.value_numeric, "f") if row.value_numeric is not None else None
                ),
                value_categorical=row.value_categorical,
                provenance=row.provenance,
                reason=row.reason,
                actor=row.actor_name,
                actor_principal_id=row.actor_principal_id,
                created_at=row.created_at,
                factor_version=FactorVersionRead.model_validate(version),
            )
            for row, version in rows
        ],
        total=total,
        limit=limit,
        offset=offset,
    )
