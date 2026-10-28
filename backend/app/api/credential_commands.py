"""Public credential writes run as one bounded transaction outside the workspace spine."""

from __future__ import annotations

import logging
from collections.abc import Callable

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.identity_reads import AuthServiceBusy, auth_service_unavailable
from app.services.command_receipts import CommandBusyError
from app.services.platform_commands import execute_bounded_command

logger = logging.getLogger(__name__)


class CommittedRefusal(Exception):
    """A refusal whose staged writes commit before it is answered."""


def run_credential_command[ResultT](db: Session, handler: Callable[[], ResultT]) -> ResultT:
    """Run ``handler`` in one transaction under the command budget and commit it once.

    Any exception rolls the transaction back, except a ``CommittedRefusal``: its staged
    writes commit and it is raised after the commit. There is no authority re-check,
    receipt or ``Idempotency-Key``; ``handler`` re-checks the credential it was given.

    Raises:
        AuthServiceBusy: A lock or statement timeout, a deadlock or the budget ended it.
        CommittedRefusal: The handler refused after staging writes that must persist.
        HTTPException: 503 for any other database error.
    """

    def staged(_deadline: float) -> ResultT | CommittedRefusal:
        try:
            return handler()
        except CommittedRefusal as refusal:
            return refusal

    try:
        outcome = execute_bounded_command(db, staged)
    except CommandBusyError:
        raise AuthServiceBusy() from None
    except SQLAlchemyError:
        logger.exception("A credential command failed in the identity store")
        raise auth_service_unavailable() from None
    if isinstance(outcome, CommittedRefusal):
        raise outcome
    return outcome
