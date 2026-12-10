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
BODY_PARSE_ERROR = "There was an error parsing the body"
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


UNKNOWN_ROLE = coded_refusal("unknown_role", message=TEXT)
OWNER_MEMBERSHIP_UNAVAILABLE = coded_refusal("owner_membership_unavailable", message=TEXT)
MATRIX_SORT_REFUSALS = (
    coded_refusal("matrix_sort_response_not_selected"),
    coded_refusal("matrix_sort_response_not_selected", message=TEXT),
)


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


REFUSED = "Refused"
RETRY_AFTER: dict[str, dict[str, object]] = {
    "Retry-After": {
        "description": "Seconds to wait before retrying a busy command",
        "schema": INTEGER,
    }
}


def _component(name: str) -> dict[str, object]:
    return {"$ref": f"#/components/schemas/{name}"}


def _excluding(name: str, codes: list[str]) -> dict[str, object]:
    # A body of this component whose code is none of the details the route names itself.
    if not codes:
        return _component(name)
    undeclared = {"properties": {"detail": {"properties": {"code": {"not": {"enum": codes}}}}}}
    return {"allOf": [_component(name), undeclared]}


def _body_code(body: Mapping[str, Any]) -> str | None:
    detail = body.get("properties", {}).get("detail", {})
    return detail.get("properties", {}).get("code", {}).get("const")


def declare_refusal(
    operation: dict[str, Any],
    status_code: int,
    description: str,
    *,
    headers: dict[str, dict[str, object]] | None = None,
    named: Mapping[str, Mapping[str, object]] | None = None,
) -> None:
    """Add the shared coded ``Refused`` body to a status, beside the details the route names.

    ``named`` maps a code to the body that declares it, added beside the route's own details.
    The route's own description, details and headers stay. A code its details or ``named``
    name validates only against them.
    """
    named = named or {}
    response = operation["responses"].get(str(status_code), {})
    schema = response.get("content", {}).get("application/json", {}).get("schema")
    branches = schema.get("anyOf", [schema]) if schema else []
    codes = sorted(
        {code for body in branches if (code := _body_code(body)) is not None} | named.keys()
    )
    declare_bodies(operation, status_code, description, *named.values(), _excluding(REFUSED, codes))
    if headers is not None and len(headers) != 0:
        operation["responses"][str(status_code)].setdefault("headers", {}).update(headers)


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
    schema = {"anyOf": [_excluding(UnprocessableContent.__name__, codes), *refusals]}
    return {
        422: {
            "description": "Validation Error",
            "content": {"application/json": {"schema": schema}},
        }
    }


def declare_validation_bodies(
    operation: dict[str, Any], named: Mapping[str, Mapping[str, object]]
) -> None:
    """Declare shared 422 bodies beside the operation's validation details."""
    response = operation["responses"]["422"]
    media = response["content"]["application/json"]
    schema = media["schema"]
    branches = schema.get("anyOf", [schema])
    generic = _component(UnprocessableContent.__name__)
    fallback, *declared = branches
    codes = set(named)
    if fallback != generic:
        codes.update(
            fallback["allOf"][1]["properties"]["detail"]["properties"]["code"]["not"]["enum"]
        )
    media["schema"] = {
        "anyOf": [
            _excluding(UnprocessableContent.__name__, sorted(codes)),
            *(branch for branch in declared if _body_code(branch) not in named),
            *named.values(),
        ]
    }


def coded_validation_responses(
    code: str, **fields: dict[str, object]
) -> dict[int | str, dict[str, Any]]:
    """Declare a 422 that is any 422 body, naming the context of a refusal with this code.

    Each keyword names a field the refusal detail carries beside the code, with its JSON schema.
    """
    return validation_responses(coded_refusal(code, **fields))
