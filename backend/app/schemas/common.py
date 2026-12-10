"""Shared validation policies and reference-only command receipt fields."""

from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Annotated, Any, TypeVar
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    Strict,
    ValidationInfo,
    WithJsonSchema,
)
from pydantic_core import PydanticUndefined

if TYPE_CHECKING:
    type SerializedFields = dict[str, object]
else:
    # Inferring a return schema from dict would replace the model schema in OpenAPI.
    SerializedFields = PydanticUndefined

Revision = Annotated[str, Field(pattern=r"^(0|[1-9][0-9]*)$")]
DIGEST_PATTERN = r"^[0-9a-f]{64}$"
Digest = Annotated[str, Field(pattern=DIGEST_PATTERN)]


StrictNumber = Annotated[float, Strict()]
# The database refuses a non-finite number; refusing it in the request model turns the
# constraint violation into a 422 naming the field (#649).
FiniteNumber = Annotated[StrictNumber, Field(allow_inf_nan=False)]
# Starlette serializes with `allow_nan=False`, so an infinity reaching the encoder is a 500
# with no route context; a response model refuses it instead (#649). Lax, because response
# values arrive from Python and include `Decimal`.
FiniteFloat = Annotated[float, Field(allow_inf_nan=False)]


# Preserve the published decimal pattern while covering Decimal's exponent form.
DecimalRead = Annotated[
    Decimal,
    WithJsonSchema(
        {
            "type": "string",
            "anyOf": [
                {
                    "type": "string",
                    "pattern": r"^(?!^[-+.]*$)[+-]?0*\d*\.?\d*$",
                    "allOf": [{"type": "string", "pattern": r"^-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?$"}],
                },
                {
                    "type": "string",
                    "pattern": r"^-?(?:0|[1-9](?:\.[0-9]+)?)E[+-][1-9][0-9]*$",
                },
            ],
        },
        mode="serialization",
    ),
]


def _require_integer_input(value: object) -> object:
    if isinstance(value, bool):
        raise ValueError("an integer cannot be a boolean")
    return value


# An inner type lets union members apply their bounds to the integer schema.
_Integer = TypeVar("_Integer", bound=int, default=int)
JsonInteger = Annotated[_Integer, BeforeValidator(_require_integer_input)]


def _require_timestamp_text(value: object) -> object:
    # A datetime arrives only from Python callers; a JSON body delivers a string. Pydantic
    # reads a numeric string as seconds since 1970, so a string float() accepts is refused.
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            float(value)
        except ValueError:
            return value
    raise ValueError("a timestamp must be an ISO 8601 string")


TimestampText = Annotated[datetime, BeforeValidator(_require_timestamp_text)]


def _normalize_instant(value: datetime, info: ValidationInfo) -> datetime:
    if value.utcoffset() is None:
        raise ValueError(f"{info.field_name} must include a UTC offset")
    return value.astimezone(UTC)


InstantText = Annotated[TimestampText, AfterValidator(_normalize_instant)]


class ResponseModel(BaseModel):
    """Require serialized fields even when their values come from defaults."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)


def allow_omitted_response_fields(*fields: str) -> Callable[[dict[str, Any]], None]:
    """Keep fields omitted by a wrap serializer optional in the schema."""

    def update_schema(schema: dict[str, Any]) -> None:
        if "required" in schema:
            schema["required"] = [name for name in schema["required"] if name not in fields]

    return update_schema


class Closed(BaseModel):
    """Reject unknown fields and keep validated instances immutable."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class ClosedStrict(Closed):
    """Reject coercion as well as unknown fields and mutation."""

    model_config = ConfigDict(strict=True)


class CommandReceiptRead[ResultT](BaseModel):
    """Reference-only command outcome shared by execution and authorized replay."""

    receipt_id: UUID
    operation: str
    idempotency_key: str
    status_code: int
    committed_at: datetime
    result: ResultT
