"""Shared validation policies and reference-only command receipt fields."""

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field, Strict

Revision = Annotated[str, Field(pattern=r"^(0|[1-9][0-9]*)$")]
DIGEST_PATTERN = r"^[0-9a-f]{64}$"
Digest = Annotated[str, Field(pattern=DIGEST_PATTERN)]


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


# The legacy TIMESTAMP(timezone=False) record stamps are filled by CURRENT_TIMESTAMP in the
# server's UTC session zone, so a naive value is a UTC instant.
RecordStamp = Annotated[datetime, AfterValidator(_as_utc)]

StrictNumber = Annotated[float, Strict()]
# The database refuses a non-finite number; refusing it in the request model turns the
# constraint violation into a 422 naming the field (#649).
FiniteNumber = Annotated[StrictNumber, Field(allow_inf_nan=False)]
# Starlette serializes with `allow_nan=False`, so an infinity reaching the encoder is a 500
# with no route context; a response model refuses it instead (#649). Lax, because response
# values arrive from Python and include `Decimal`.
FiniteFloat = Annotated[float, Field(allow_inf_nan=False)]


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
