"""Request-side pieces shared by scoped commands: the idempotency key and versioned ETags."""

from __future__ import annotations

import re
from typing import Annotated
from uuid import UUID

from fastapi import Header, HTTPException, Response, status

from app.core.http import NO_STORE
from app.models.domain import CommandReceipt
from app.services.command_receipts import (
    PreconditionFailedError,
    PreconditionRequiredError,
)

IDEMPOTENCY_KEY_HEADER = "Idempotency-Key"
IDEMPOTENCY_KEY_PATTERN = re.compile(r"^[A-Za-z0-9._~:-]{8,128}$")
RECEIPT_ID_HEADER = "Command-Receipt-ID"
REPLAYED_HEADER = "Command-Replayed"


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


def apply_receipt_headers(
    response: Response,
    receipt: CommandReceipt,
    *,
    replayed: bool = False,
    etag: str | None = None,
    location: str | None = None,
) -> None:
    """Set command status and receipt identity with explicitly selected resource headers."""
    response.status_code = receipt.status_code
    response.headers.update(NO_STORE)
    response.headers[RECEIPT_ID_HEADER] = str(receipt.id)
    if replayed:
        response.headers[REPLAYED_HEADER] = "true"
    if etag is not None:
        response.headers["ETag"] = etag
    if location is not None:
        response.headers["Location"] = location


def assert_record_revision(
    kind: str, object_id: UUID, record_revision: int, precondition: str | None
) -> None:
    """Require the exact current record revision before applying a versioned command.

    Raises:
        PreconditionRequiredError: ``If-Match`` was absent.
        PreconditionFailedError: ``If-Match`` did not name the current revision.
    """
    etag = versioned_etag(kind, object_id, record_revision)
    if precondition is None:
        raise PreconditionRequiredError()
    if precondition != etag:
        raise PreconditionFailedError(current_record_revision=record_revision, etag=etag)
