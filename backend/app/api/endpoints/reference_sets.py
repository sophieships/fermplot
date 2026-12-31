from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, Response
from sqlalchemy.orm import Session

from app.api.admission import demo_preparation, get_scientific_db
from app.api.command_routes import no_store_route, run_scoped_command, versioned_command_response
from app.auth import (
    active_workspace,
    require_idempotency_key,
    require_workspace_scientist,
    require_workspace_viewer,
)
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.schemas.auth import Principal
from app.schemas.reference_sets import (
    ReferenceComparison,
    ReferenceCreate,
    ReferenceReceipt,
    ReferenceResult,
    ReferenceSetRead,
)
from app.schemas.series import EventKindCode, EventOccurrence
from app.services.command_receipts import CommandRequest
from app.services.reference_sets import compare_reference, reference_sets, save_set, visible_set

router = APIRouter(route_class=no_store_route("invalid_reference_request"))


@router.get("/reference-sets", dependencies=[Depends(require_workspace_viewer)])
@limiter.limit(DATA_LIMIT)
def list_reference_sets(
    request: Request,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> list[ReferenceSetRead]:
    return reference_sets(db, active_workspace(actor).id)


@router.post(
    "/reference-sets", status_code=201, dependencies=[Depends(require_workspace_scientist)]
)
@limiter.limit(WRITE_LIMIT)
def save_reference_set(
    request: Request,
    response: Response,
    body: ReferenceCreate,
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
    key: str = Depends(require_idempotency_key),
) -> ReferenceReceipt:
    outcome = run_scoped_command(
        request,
        db,
        actor,
        CommandRequest(
            operation="reference_set.create",
            idempotency_key=key,
            path={},
            body=body.model_dump(mode="json"),
        ),
        handler=lambda context: save_set(db, context, body),
        check_visibility=lambda: None,
        minimum_role="scientist",
        capability=None,
    )
    return versioned_command_response(response, outcome, ReferenceReceipt, ReferenceResult)


@router.put(
    "/reference-sets/{set_id}",
    dependencies=[Depends(require_workspace_scientist)],
    responses={
        412: {"description": "The set has changed"},
        428: {"description": "Supply the set revision in If-Match"},
    },
)
@limiter.limit(WRITE_LIMIT)
def update_reference_set(
    request: Request,
    response: Response,
    set_id: UUID,
    body: ReferenceCreate,
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
    key: str = Depends(require_idempotency_key),
    if_match: str | None = Header(None, alias="If-Match"),
) -> ReferenceReceipt:
    outcome = run_scoped_command(
        request,
        db,
        actor,
        CommandRequest(
            operation="reference_set.update",
            idempotency_key=key,
            path={"set_id": str(set_id)},
            body=body.model_dump(mode="json"),
            precondition=if_match,
        ),
        handler=lambda context: save_set(db, context, body, set_id),
        check_visibility=lambda: visible_set(db, active_workspace(actor).id, set_id),
        minimum_role="scientist",
        capability=None,
    )
    return versioned_command_response(response, outcome, ReferenceReceipt, ReferenceResult)


@router.get(
    "/reference-sets/{set_id}/runs/{run_id}",
    dependencies=[Depends(require_workspace_viewer), Depends(demo_preparation)],
)
@limiter.limit(DATA_LIMIT)
def get_reference_band(
    request: Request,
    set_id: UUID,
    run_id: UUID,
    event_anchor_kind: EventKindCode | None = None,
    occurrence: EventOccurrence = "first",
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> ReferenceComparison:
    return compare_reference(db, actor, set_id, run_id, event_anchor_kind, occurrence)
