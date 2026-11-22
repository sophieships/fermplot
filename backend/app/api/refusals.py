"""Render domain refusals as HTTP responses, and declare the bodies they answer with."""

from typing import Annotated, Any, Literal, NotRequired, TypedDict, cast

from fastapi import Request
from fastapi.openapi.utils import validation_error_definition
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, WithJsonSchema, with_config

from app.core.digests import ASCII_COMPACT_FINITE, canonical_bytes
from app.kernel.refusals import Refusal


RequestFieldErrors = Annotated[
    list[dict[str, Any]],
    WithJsonSchema({"type": "array", "items": validation_error_definition}),
]


@with_config(ConfigDict(extra="forbid"))
class NulCharacterRefusal(TypedDict):
    """A request that carries NUL, and the first place it does."""

    code: Literal["nul_character"]
    location: list[str | int]


@with_config(ConfigDict(extra="allow"))
class CodedRefusal(TypedDict):
    """A refusal's snake_case code, the sentence a person reads, and any context beside them."""

    code: str
    message: NotRequired[str]


class UnprocessableContent(BaseModel):
    """A 422: FastAPI's validation errors, or a refusal with a code."""

    detail: RequestFieldErrors | NulCharacterRefusal | CodedRefusal


UNPROCESSABLE: dict[int | str, dict[str, Any]] = {
    422: {"description": "Validation Error", "model": UnprocessableContent}
}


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


def _refused(detail: dict[str, object]) -> dict[str, object]:
    return {"type": "object", "required": ["detail"], "properties": {"detail": detail}}


def refusal_responses(
    status_code: int, description: str, *details: dict[str, object]
) -> dict[int | str, dict[str, Any]]:
    """Declare a refusal status whose body's ``detail`` is one of these."""
    schema = {"anyOf": [_refused(detail) for detail in details]}
    return {
        status_code: {
            "description": description,
            "content": {"application/json": {"schema": schema}},
        }
    }


def _declared_code(detail: dict[str, object]) -> str:
    return cast(dict[str, dict[str, str]], detail["properties"])["code"]["const"]


def validation_responses(*details: dict[str, object]) -> dict[int | str, dict[str, Any]]:
    """Declare a 422 that is any 422 body, naming the context of these refusal details.

    A code these details name validates only against them, never as a bare coded refusal.
    """
    refusals = [_refused(detail) for detail in details]
    codes = sorted({_declared_code(detail) for detail in details})
    unprocessable = {"$ref": f"#/components/schemas/{UnprocessableContent.__name__}"}
    undeclared = {"properties": {"detail": {"properties": {"code": {"not": {"enum": codes}}}}}}
    schema = {"anyOf": [{"allOf": [unprocessable, undeclared]}, *refusals]}
    return {
        422: {
            "description": "Validation Error",
            "content": {"application/json": {"schema": schema}},
        }
    }


def coded_validation_responses(
    code: str, **fields: dict[str, object]
) -> dict[int | str, dict[str, Any]]:
    """Declare a 422 that is any 422 body, naming the context of a refusal with this code.

    Each keyword names a field the refusal detail carries beside the code, with its JSON schema.
    """
    return validation_responses(coded_refusal(code, **fields))
