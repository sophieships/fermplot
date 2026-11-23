"""Render domain refusals as HTTP responses, and declare the bodies they answer with."""

from collections import defaultdict
from collections.abc import Mapping
from typing import Annotated, Any, Literal, NotRequired, TypedDict, cast

from fastapi import Request
from fastapi.openapi.utils import validation_error_definition
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, WithJsonSchema, with_config

from app.core.digests import ASCII_COMPACT_FINITE, canonical_bytes
from app.kernel.refusals import Refusal

TEXT: dict[str, object] = {"type": "string"}
INTEGER: dict[str, object] = {"type": "integer"}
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

    code: Annotated[str, WithJsonSchema({**TEXT, "not": {"const": "nul_character"}})]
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


def _properties(detail: dict[str, object]) -> dict[str, dict[str, str]]:
    return cast(dict[str, dict[str, str]], detail["properties"])


def _declared_code(detail: dict[str, object]) -> str:
    return _properties(detail)["code"]["const"]


def _one_variant_each(details: tuple[dict[str, object], ...]) -> list[dict[str, object]]:
    # Details that share a code differ by their context fields, and a detail admits fields it
    # does not declare. Each refuses the fields only its siblings declare, so a body that
    # carries one variant's field conforms through that variant or not at all.
    declared: defaultdict[str, set[str]] = defaultdict(set)
    for detail in details:
        declared[_declared_code(detail)].update(_properties(detail))
    variants = []
    for detail in details:
        foreign = sorted(declared[_declared_code(detail)] - _properties(detail).keys())
        if foreign:
            detail = {**detail, "not": {"anyOf": [{"required": [name]} for name in foreign]}}
        variants.append(detail)
    return variants


def validation_responses(*details: dict[str, object]) -> dict[int | str, dict[str, Any]]:
    """Declare a 422 that is any 422 body, naming the context of these refusal details.

    A code these details name validates only against them, never as a bare coded refusal,
    and a body validates against one detail of its code at most.
    """
    refusals = [refusal_body(detail) for detail in _one_variant_each(details)]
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
