"""Render domain refusals as HTTP responses."""

from fastapi import Request
from fastapi.responses import JSONResponse

from app.kernel.refusals import Refusal


def refusal_response(refusal: Refusal, **body: object) -> JSONResponse:
    """Answer with the refusal's status, detail and headers, plus any top-level body fields."""
    return JSONResponse(
        status_code=refusal.status,
        content={"detail": refusal.detail, **body},
        headers=refusal.headers or None,
    )


def refusal_handler(request: Request, exc: Refusal) -> JSONResponse:
    """Render a refusal that reached the application boundary."""
    return refusal_response(exc)
