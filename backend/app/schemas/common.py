"""Shared validation policies and reference-only command receipt fields."""

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

Revision = Annotated[str, Field(pattern=r"^(0|[1-9][0-9]*)$")]
DIGEST_PATTERN = r"^[0-9a-f]{64}$"
Digest = Annotated[str, Field(pattern=DIGEST_PATTERN)]


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


# The legacy TIMESTAMP(timezone=False) record stamps are filled by CURRENT_TIMESTAMP in the
# server's UTC session zone, so a naive value is a UTC instant.
RecordStamp = Annotated[datetime, AfterValidator(_as_utc)]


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
