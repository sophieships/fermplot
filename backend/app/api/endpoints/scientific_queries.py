"""Typed bounded scientific queries over series, retained responses and study tables."""

from collections.abc import Iterator
from uuid import UUID

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from sqlalchemy.orm import Session

from app.core.authorization import active_workspace, require_workspace_viewer
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db, get_scientific_db
from app.schemas.auth import Principal
from app.schemas.scientific_queries import (
    ADMISSION_TTL_SECONDS,
    REQUEST_BYTES,
    QueryEstimateResponse,
    ScientificQuery,
    ScientificQueryResult,
)
from app.services.scientific_admission import (
    AdmissionRefused,
    admit_preparation,
    finish_preparation,
)
from app.services.scientific_queries import QueryRefused, estimate_query, run_query

NO_STORE = {"Cache-Control": "private, no-store"}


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
    return estimate_query(db, actor, query)


def admitted_preparation(
    actor: Principal = Depends(require_workspace_viewer),
    control: Session = Depends(get_db),
) -> Iterator[UUID]:
    """Hold one shared interactive preparation slot for the length of this query.

    The control transaction commits before the scientific snapshot opens, so no admission
    lock is held while the query reads, and the slot is released in a second short
    transaction whether the query succeeded, refused or raised.
    """
    try:
        token = admit_preparation(
            control,
            workspace_id=active_workspace(actor).id,
            principal_id=actor.id,
            ttl_seconds=ADMISSION_TTL_SECONDS,
        ).token
        control.commit()
    except AdmissionRefused as exc:
        control.rollback()
        raise HTTPException(429, detail=exc.detail, headers=NO_STORE) from exc
    except Exception:
        control.rollback()
        raise
    try:
        yield token
    finally:
        try:
            finish_preparation(control, token)
            control.commit()
        except Exception:
            control.rollback()
            raise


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
    admission: UUID = Depends(admitted_preparation),
    db: Session = Depends(get_scientific_db, scope="function"),
):
    """Run one typed query, or refuse the whole selection with structured diagnostics."""
    return run_query(db, actor, query)
