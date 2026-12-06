"""Typed bounded scientific queries over series, retained responses and study tables."""

from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from app.api.admission import PreparationSlot, admitted_preparation
from app.api.command_routes import no_store_route
from app.api.refusals import coded_refusal, refusal_responses
from app.core.authorization import require_workspace_viewer
from app.core.delegated_credentials import assert_workspace_resource_mode
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_scientific_db
from app.kernel.wire import NO_STORE
from app.schemas.auth import Principal
from app.schemas.scientific_queries import (
    REQUEST_BYTES,
    PreparedQuery,
    QueryEstimateResponse,
    QueryRefusal,
    ScientificQuery,
    ScientificQueryResult,
)
from app.services.scientific_queries import estimate_query, run_query

router = APIRouter(route_class=no_store_route("invalid_scientific_query"))
_BYTE_REFUSAL = coded_refusal(
    "scientific_query_refused",
    refusals={"type": "array", "items": QueryRefusal.model_json_schema()},
)


def require_bounded_request(request: Request) -> None:
    """Refuse an interactive query body above the shared 64 KiB request ceiling."""
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > REQUEST_BYTES:
        raise HTTPException(
            413,
            detail={
                "code": "scientific_query_refused",
                "refusals": [
                    {
                        "limit": "request_bytes",
                        "requested": int(declared),
                        "allowed": REQUEST_BYTES,
                    }
                ],
            },
            headers=NO_STORE,
        )


def _assert_query_within_grant(actor: Principal, query: ScientificQuery) -> None:
    """Refuse an experiment-shaped query to a credential fixed to individual runs.

    The study modes resolve their selection from experiment membership, which a
    fixed-run grant is defined never to follow.
    """
    if isinstance(query, PreparedQuery):
        assert_workspace_resource_mode(actor)


@router.post(
    "/scientific-queries/estimate",
    response_model=QueryEstimateResponse,
    operation_id="estimate_scientific_query",
    dependencies=[Depends(require_bounded_request), Depends(require_workspace_viewer)],
    responses=refusal_responses(413, "The request body exceeds its byte limit", _BYTE_REFUSAL),
)
@limiter.limit(DATA_LIMIT)
def post_estimate(
    request: Request,
    query: ScientificQuery = Body(),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> QueryEstimateResponse:
    """Report the effective ceilings and bounded counts without extracting observations."""
    _assert_query_within_grant(actor, query)
    return estimate_query(db, actor, query)


@router.post(
    "/scientific-queries",
    response_model=ScientificQueryResult,
    operation_id="run_scientific_query",
    dependencies=[Depends(require_bounded_request), Depends(require_workspace_viewer)],
    responses=refusal_responses(
        413, "The request body or serialized result exceeds its byte limit", _BYTE_REFUSAL
    ),
)
@limiter.limit(DATA_LIMIT)
def post_query(
    request: Request,
    query: ScientificQuery = Body(),
    actor: Principal = Depends(require_workspace_viewer),
    slot: PreparationSlot = Depends(admitted_preparation),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> Response:
    """Run one typed query, or refuse the whole selection with structured diagnostics."""
    _assert_query_within_grant(actor, query)
    return run_query(db, actor, query)
