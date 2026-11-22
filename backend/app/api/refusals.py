"""Render domain refusals as HTTP responses."""

from collections.abc import Mapping
from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse

from app.core.digests import ASCII_COMPACT_FINITE, canonical_bytes
from app.kernel.refusals import Refusal


class _AsciiJSONResponse(JSONResponse):
    # A refusal can quote request text holding a lone surrogate, which UTF-8 cannot encode.
    def render(self, content: Any) -> bytes:
        return canonical_bytes(content, ASCII_COMPACT_FINITE)


def refusal_response(refusal: Refusal, **body: object) -> JSONResponse:
    """Answer with the refusal's status, detail and headers, plus any top-level body fields."""
    return _AsciiJSONResponse(
        status_code=refusal.status,
        content={"detail": refusal.detail, **body},
        headers=refusal.headers or None,
    )


def refusal_handler(request: Request, exc: Refusal) -> JSONResponse:
    """Render a refusal that reached the application boundary."""
    return refusal_response(exc)


def coded_refusal(code: str, **fields: dict[str, object]) -> dict[str, object]:
    """Describe a refusal detail: its code and each field it carries, with its JSON schema."""
    return {
        "type": "object",
        "required": ["code", *fields],
        "properties": {"code": {"type": "string", "const": code}, **fields},
    }


def refusal_body(detail: dict[str, object]) -> dict[str, object]:
    """Describe the response body that carries this refusal detail."""
    return {"type": "object", "required": ["detail"], "properties": {"detail": detail}}


def declare_bodies(
    operation: dict[str, Any], status_code: int, description: str, *bodies: Mapping[str, object]
) -> None:
    """Add these bodies to the ones an OpenAPI operation already declares for a status."""
    response = operation["responses"].setdefault(str(status_code), {"description": description})
    media = response.setdefault("content", {}).setdefault("application/json", {})
    declared = media["schema"].get("anyOf", [media["schema"]]) if "schema" in media else []
    branches = [*declared, *bodies]
    media["schema"] = branches[0] if len(branches) == 1 else {"anyOf": branches}


def refusal_responses(
    status_code: int, description: str, *details: dict[str, object]
) -> dict[int | str, dict[str, Any]]:
    """Declare a refusal status whose body's ``detail`` is one of these."""
    schema = {"anyOf": [refusal_body(detail) for detail in details]}
    return {
        status_code: {
            "description": description,
            "content": {"application/json": {"schema": schema}},
        }
    }


def validation_responses(*details: dict[str, object]) -> dict[int | str, dict[str, Any]]:
    """Declare a 422 that is FastAPI's validation error or a refusal with one of these details."""
    refusals = [refusal_body(detail) for detail in details]
    schema = {"anyOf": [{"$ref": "#/components/schemas/HTTPValidationError"}, *refusals]}
    return {
        422: {
            "description": "Validation Error",
            "content": {"application/json": {"schema": schema}},
        }
    }


def coded_validation_responses(
    code: str, **fields: dict[str, object]
) -> dict[int | str, dict[str, Any]]:
    """Declare a 422 that is either FastAPI's validation error or a refusal with this code.

    Each keyword names a field the refusal detail carries beside the code, with its JSON schema.
    """
    return validation_responses(coded_refusal(code, **fields))
