"""Request-side pieces shared by scoped commands: the idempotency key and versioned ETags."""

from __future__ import annotations

import re
from typing import Annotated
from uuid import UUID

from fastapi import Header, HTTPException, status

IDEMPOTENCY_KEY_HEADER = "Idempotency-Key"
IDEMPOTENCY_KEY_PATTERN = re.compile(r"^[A-Za-z0-9._~:-]{8,128}$")
RECEIPT_ID_HEADER = "Command-Receipt-ID"
REPLAYED_HEADER = "Command-Replayed"
COMMAND_CACHE_CONTROL = "private, no-store"


def require_idempotency_key(
    idempotency_key: Annotated[str | None, Header(alias=IDEMPOTENCY_KEY_HEADER)] = None,
) -> str:
    """Return the validated client key that scopes a command receipt.

    Raises:
        HTTPException: 422 ``idempotency_key_required`` when absent,
            ``idempotency_key_invalid`` when outside the accepted pattern.
    """
    if idempotency_key is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "idempotency_key_required"},
        )
    if not IDEMPOTENCY_KEY_PATTERN.fullmatch(idempotency_key):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "idempotency_key_invalid"},
        )
    return idempotency_key


def versioned_etag(kind: str, object_id: UUID, record_revision: int) -> str:
    """Return the strong ETag ``"<kind>:<id>:<record_revision>"`` for a versioned record."""
    return f'"{kind}:{object_id}:{record_revision}"'
