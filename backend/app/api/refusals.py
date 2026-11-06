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


def coded_validation_responses(code: str, **fields: dict[str, object]) -> dict[int, dict]:
    """Declare a 422 that is either FastAPI's validation error or a refusal with this code.

    Each keyword names a field the refusal detail carries beside the code, with its JSON schema.
    """
    detail = {
        "type": "object",
        "required": ["code", *fields],
        "properties": {"code": {"type": "string", "const": code}, **fields},
    }
    refusal = {"type": "object", "required": ["detail"], "properties": {"detail": detail}}
    schema = {"anyOf": [{"$ref": "#/components/schemas/HTTPValidationError"}, refusal]}
    return {
        422: {
            "description": "Validation Error",
            "content": {"application/json": {"schema": schema}},
        }
    }
