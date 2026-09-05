"""Bounded snapshot reads and atomic commands for authored experiment designs."""

from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api.endpoints.experiments import _command_response
from app.core.authorization import (
    active_workspace,
    get_authorization_context,
    require_workspace_scientist,
    require_workspace_viewer,
)
from app.core.commands import COMMAND_CACHE_CONTROL, require_idempotency_key, versioned_etag
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db, get_scientific_db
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
    UnitBatch,
    UnitListResponse,
)
from app.schemas.experiments import CommandReceiptRead
from app.services.command_receipts import CommandRequest
from app.services.experiment_design import (
    check_design_visibility,
    edit_conditions,
    edit_factors,
    edit_units,
)
from app.services.experiments import visible_experiment


class DesignRoute(APIRoute):
    """Bound request bytes before parsing and return compact batch diagnostics."""

    def get_route_handler(self):
        """Enforce design payload and diagnostic limits before the response is sent."""
        handler = super().get_route_handler()

        async def bounded_handler(request: Request):
            if request.method in {"PUT", "POST"}:
                chunks = []
                size = 0
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > 4 * 1024 * 1024:
                        raise HTTPException(413, detail={"code": "command_body_too_large"})
                    chunks.append(chunk)
                request._body = b"".join(chunks)
            try:
                return await handler(request)
            except RequestValidationError as exc:
                errors = exc.errors()
                raise HTTPException(
                    422,
                    detail={
                        "code": "design_validation_failed",
                        "errors": [
                            {
                                "pointer": "/"
                                + "/".join(
                                    str(part).replace("~", "~0").replace("/", "~1")
                                    for part in error["loc"]
                                    if part
                                    not in {
                                        "body",
                                        "FactorUpsert",
                                        "RetireDesignItem",
                                        "UnitUpsert",
                                        "ConditionValue",
                                        "ConditionClear",
                                    }
                                ),
                                "code": error["type"],
                            }
                            for error in errors[:100]
                        ],
                        "error_total": len(errors),
                    },
                ) from exc

        return bounded_handler


router = APIRouter(route_class=DesignRoute)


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
    request, response, db, actor, experiment_id, body, key, if_match, operation, handler
):
    values = body.model_dump(mode="json", exclude_unset=True)
    return _command_response(
        request,
        response,
        db,
        actor,
        CommandRequest(
            operation=operation,
            idempotency_key=key,
            path={"experiment_id": str(experiment_id)},
            body=values,
            precondition=if_match,
        ),
        experiment_id,
        handler=lambda context: handler(db, context, experiment_id),
        design_visibility=lambda: check_design_visibility(
            db, active_workspace(actor).id, experiment_id, values
        ),
    )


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
):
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
):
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
    key: str = Depends(require_idempotency_key),
    if_match: str | None = Header(None, alias="If-Match"),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
):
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
    )


def _read_headers(db, actor, experiment_id, response):
    workspace_id = active_workspace(actor).id
    experiment = visible_experiment(db, workspace_id, experiment_id)
    response.headers["Cache-Control"] = COMMAND_CACHE_CONTROL
    response.headers["ETag"] = versioned_etag(
        "experiment", experiment_id, experiment.record_revision
    )
    return workspace_id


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
    offset: int = Query(0, ge=0),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db),
):
    """Read one bounded snapshot of stable factors and their latest versions."""
    workspace_id = _read_headers(db, actor, experiment_id, response)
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
    offset: int = Query(0, ge=0),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db),
):
    """Read a bounded snapshot of planned units with explicit scientific roles."""
    workspace_id = _read_headers(db, actor, experiment_id, response)
    if unit_id is not None and unit_ids is not None:
        raise HTTPException(422, detail={"code": "unit_filter_conflict"})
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
    return UnitListResponse(
        units=[PlannedUnitRead.model_validate(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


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
    offset: int = Query(0, ge=0),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db),
):
    """Read current assignments with their pinned immutable definitions."""
    workspace_id = _read_headers(db, actor, experiment_id, response)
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
            ConditionAssignment.superseded_at.is_(None),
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
                factor_id=row.factor_id,
                kind=row.kind,
                value_numeric=str(row.value_numeric) if row.value_numeric is not None else None,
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
