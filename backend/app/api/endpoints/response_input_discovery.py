"""Metadata-only discovery for study response bindings and selected metric UUIDs."""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.api.admission import get_scientific_db
from app.api.command_routes import no_store_route
from app.api.endpoints.metric_reads import METRIC_MISSING
from app.auth import active_workspace, require_auth, require_workspace_viewer
from app.core.listing import Offset
from app.core.rate_limit import DATA_LIMIT, limiter
from app.core.run_event_limits import EVENT_TYPE_MAX
from app.kernel.refusals import Refusal, RefusalKind
from app.schemas.auth import Principal
from app.schemas.response_input_discovery import (
    DiscoverySelection,
    ResponseAcquisitionPage,
    ResponseEventPage,
    ResponseInputRunPage,
    ResponsePhasePage,
    RunAcquisitionPage,
    SelectedMetricsRead,
)
from app.services.response_input_discovery import (
    list_input_acquisitions,
    list_input_events,
    list_input_phases,
    list_input_runs,
    list_run_acquisitions,
    selected_metrics,
)

router = APIRouter(route_class=no_store_route("invalid_response_input_selection"))
metric_router = APIRouter(route_class=no_store_route("invalid_response_input_selection"))
run_router = APIRouter(route_class=no_store_route("invalid_response_input_selection"))


def _selection(
    ids: list[UUID] | None = Query(None, min_length=1, max_length=200),
    limit: int = Query(50, ge=1, le=200),
    offset: Offset = 0,
) -> DiscoverySelection:
    try:
        return DiscoverySelection(ids=ids, limit=limit, offset=offset)
    except ValidationError as exc:
        raise Refusal(
            RefusalKind.INVALID,
            "invalid_response_input_selection",
            message="Check the request fields and try again.",
        ) from exc


@router.get(
    "/experiments/{experiment_id}/response-input-runs",
    response_model=ResponseInputRunPage,
    operation_id="list_response_input_runs",
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_input_runs(
    request: Request,
    experiment_id: UUID,
    include_references: bool = False,
    include_archived: bool = False,
    search: str | None = Query(None, min_length=1, max_length=120),
    selection: DiscoverySelection = Depends(_selection),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> ResponseInputRunPage:
    """Discover current home members and explicitly included labeled references."""
    return list_input_runs(
        db,
        active_workspace(actor).id,
        experiment_id,
        selection,
        include_references=include_references,
        include_archived=include_archived,
        search=search,
    )


@router.get(
    "/experiments/{experiment_id}/response-input-runs/{run_id}/acquisitions",
    response_model=ResponseAcquisitionPage,
    operation_id="list_response_input_acquisitions",
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_input_acquisitions(
    request: Request,
    experiment_id: UUID,
    run_id: UUID,
    as_reference: bool = False,
    source_kind: Literal["timeseries", "assay"] | None = None,
    search: str | None = Query(None, min_length=1, max_length=120),
    selection: DiscoverySelection = Depends(_selection),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> ResponseAcquisitionPage:
    """Discover recorded source-kind identities without chart or observation selection."""
    return list_input_acquisitions(
        db,
        active_workspace(actor).id,
        experiment_id,
        run_id,
        selection,
        as_reference=as_reference,
        source_kind=source_kind,
        search=search,
    )


@router.get(
    "/experiments/{experiment_id}/response-input-runs/{run_id}/events",
    response_model=ResponseEventPage,
    operation_id="list_response_input_events",
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_input_events(
    request: Request,
    experiment_id: UUID,
    run_id: UUID,
    as_reference: bool = False,
    event_type: str | None = Query(None, min_length=1, max_length=EVENT_TYPE_MAX),
    selection: DiscoverySelection = Depends(_selection),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> ResponseEventPage:
    """Discover bounded recorded event instants, preserving untimed entries."""
    return list_input_events(
        db,
        active_workspace(actor).id,
        experiment_id,
        run_id,
        selection,
        as_reference=as_reference,
        event_type=event_type,
    )


@router.get(
    "/experiments/{experiment_id}/response-input-runs/{run_id}/phases",
    response_model=ResponsePhasePage,
    operation_id="list_response_input_phases",
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_input_phases(
    request: Request,
    experiment_id: UUID,
    run_id: UUID,
    as_reference: bool = False,
    phase_type: str | None = Query(None, min_length=1, max_length=50),
    selection: DiscoverySelection = Depends(_selection),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> ResponsePhasePage:
    """Discover recorded phase identities with absent and event-anchored bounds intact."""
    return list_input_phases(
        db,
        active_workspace(actor).id,
        experiment_id,
        run_id,
        selection,
        as_reference=as_reference,
        phase_type=phase_type,
    )


@run_router.get(
    "/runs/{run_id}/acquisitions",
    response_model=RunAcquisitionPage,
    operation_id="list_run_acquisitions",
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_run_acquisitions(
    request: Request,
    run_id: UUID,
    source_kind: Literal["timeseries", "assay"] | None = None,
    search: str | None = Query(None, min_length=1, max_length=120),
    selection: DiscoverySelection = Depends(_selection),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> RunAcquisitionPage:
    """Discover one run's recorded acquisitions for choosing them by name."""
    return list_run_acquisitions(
        db,
        active_workspace(actor).id,
        run_id,
        selection,
        source_kind=source_kind,
        search=search,
    )


@metric_router.get(
    "/metric-types/selected",
    response_model=SelectedMetricsRead,
    operation_id="get_selected_metric_types",
    responses=METRIC_MISSING,
    dependencies=[Depends(require_auth)],
)
@limiter.limit(DATA_LIMIT)
def get_selected_metrics(
    request: Request,
    ids: list[UUID] = Query(..., min_length=1, max_length=12),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> SelectedMetricsRead:
    """Resolve saved metric UUIDs without hiding inactive or unreviewed definitions."""
    return selected_metrics(db, ids)
