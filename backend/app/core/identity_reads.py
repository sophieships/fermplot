"""Translate a failed identity-store read into the refusal its caller answers."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from fastapi import HTTPException, status
from sqlalchemy.exc import SQLAlchemyError

from app.kernel.database_waits import is_bounded_wait_error
from app.kernel.refusals import Refusal, RefusalKind

logger = logging.getLogger(__name__)

AUTH_SERVICE_UNAVAILABLE_DETAIL = "Authentication service temporarily unavailable"


class AuthServiceBusy(Refusal):
    """An identity read or credential command ran out of its lock or statement allowance."""

    def __init__(self) -> None:
        super().__init__(
            RefusalKind.UNAVAILABLE, "auth_service_busy", headers={"Retry-After": "1"}
        )


def auth_service_unavailable() -> HTTPException:
    """Return the 503 for an identity store that could not be read or written."""
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=AUTH_SERVICE_UNAVAILABLE_DETAIL,
    )


@contextmanager
def identity_read(
    failure: str, *args: object, busy: Callable[[], Exception] = AuthServiceBusy
) -> Iterator[None]:
    """Answer a timed-out read with ``busy`` and any other database error with a 503.

    ``failure`` and ``args`` are the log message for an error that is not a timeout.

    Raises:
        Exception: ``busy()`` for a lock or statement timeout.
        HTTPException: 503 for any other database error.
    """
    try:
        yield
    except SQLAlchemyError as exc:
        if is_bounded_wait_error(exc):
            raise busy() from None
        logger.exception(failure, *args)
        raise auth_service_unavailable() from None
