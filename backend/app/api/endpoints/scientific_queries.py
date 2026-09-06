"""Typed bounded scientific queries over series, retained responses and study tables."""

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from sqlalchemy.orm import Session

from app.api.admission import PreparationSlot, admitted_preparation
from app.core.authorization import require_workspace_viewer
from app.core.delegated_credentials import assert_workspace_resource_mode
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_scientific_db
from app.schemas.auth import Principal
from app.schemas.scientific_queries import (
    REQUEST_BYTES,
    PreparedQuery,
    QueryEstimateResponse,
    ScientificQuery,
    ScientificQueryResult,
)
from app.services.scientific_queries import (
    NO_STORE,
    QueryRefused,
    estimate_query,
    run_query,
)


class QueryRoute(APIRoute):
    """Keep every typed query response private and refuse an oversized request body."""

    def get_route_handler(self):
        """Apply no-store to results and structured refusals to malformed queries."""
        handler = super().get_route_handler()

        async def no_store(request: Request):
            try:
                response = await handler(request)
            except RequestValidationError as exc:
                raise HTTPException(
                    422, detail={"code": "invalid_scientific_query"}, headers=NO_STORE
                ) from exc
            except QueryRefused as exc:
                raise exc.as_http() from exc
            except HTTPException as exc:
                exc.headers = {**(exc.headers or {}), **NO_STORE}
                raise
            response.headers["Cache-Control"] = "private, no-store"
            return response

        return no_store


router = APIRouter(route_class=QueryRoute)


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
)
@limiter.limit(DATA_LIMIT)
def post_estimate(
    request: Request,
    query: ScientificQuery = Body(),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db, scope="function"),
):
    """Report the effective ceilings and bounded counts without extracting observations."""
    _assert_query_within_grant(actor, query)
    return estimate_query(db, actor, query)


@router.post(
    "/scientific-queries",
    response_model=ScientificQueryResult,
    operation_id="run_scientific_query",
    dependencies=[Depends(require_bounded_request), Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def post_query(
    request: Request,
    query: ScientificQuery = Body(),
    actor: Principal = Depends(require_workspace_viewer),
    slot: PreparationSlot = Depends(admitted_preparation),
    db: Session = Depends(get_scientific_db, scope="function"),
):
    """Run one typed query, or refuse the whole selection with structured diagnostics."""
    _assert_query_within_grant(actor, query)
    return run_query(db, actor, query)
