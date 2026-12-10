"""Request-side pieces shared by scoped commands: the idempotency key and versioned ETags."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import Header, Response

from app.kernel.refusals import Refusal, RefusalKind
from app.kernel.wire import (
    IDEMPOTENCY_KEY_HEADER,
    IDEMPOTENCY_KEY_PATTERN,
    NO_STORE,
    RECEIPT_ID_HEADER,
    REPLAYED_HEADER,
    versioned_etag,
)
from app.models.domain import CommandReceipt
from app.services.command_receipts import (
    PreconditionFailedError,
    PreconditionRequiredError,
)


def require_idempotency_key(
    idempotency_key: Annotated[str | None, Header(alias=IDEMPOTENCY_KEY_HEADER)] = None,
) -> str:
    """Return the validated client key of a command whose retry must not apply twice.

    A command takes this when it creates an object or when its repeat could store what the
    first request did not. Without the key, a retry after a lost response would create the
    object a second time or apply a second change.

    Raises:
        Refusal: 422 ``idempotency_key_required`` when absent,
            ``idempotency_key_invalid`` when outside the accepted pattern.
    """
    if idempotency_key is None:
        raise Refusal(
            RefusalKind.INVALID,
            "idempotency_key_required",
            message="Send an Idempotency-Key header with this request.",
        )
    if not IDEMPOTENCY_KEY_PATTERN.fullmatch(idempotency_key):
        raise Refusal(
            RefusalKind.INVALID,
            "idempotency_key_invalid",
            message="The Idempotency-Key header has an invalid format.",
        )
    return idempotency_key


def optional_idempotency_key(
    idempotency_key: Annotated[str | None, Header(alias=IDEMPOTENCY_KEY_HEADER)] = None,
) -> str | None:
    """Return the validated client key, if one was sent, of a command that may go without.

    A workspace command takes this only when it creates nothing and a repeat stores what
    the first request stored: an update, a delete, a state transition or an association of
    objects the request names. The scoped command runner mints a key for such a request
    sent without one.

    Raises:
        Refusal: 422 ``idempotency_key_invalid`` when outside the accepted pattern.
    """
    return None if idempotency_key is None else require_idempotency_key(idempotency_key)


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
