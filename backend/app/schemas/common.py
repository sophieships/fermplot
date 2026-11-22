"""Shared validation policies and reference-only command receipt fields."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

Revision = Annotated[str, Field(pattern=r"^(0|[1-9][0-9]*)$")]
DIGEST_PATTERN = r"^[0-9a-f]{64}$"
Digest = Annotated[str, Field(pattern=DIGEST_PATTERN)]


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
