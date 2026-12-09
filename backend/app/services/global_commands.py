"""Bounded transactions for platform and credential writes."""

import logging
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from typing import Literal

from fastapi import HTTPException
from sqlalchemy import Connection, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.authorization import require_platform_admin
from app.core.identity_reads import AuthServiceBusy, auth_service_unavailable
from app.schemas.auth import Principal
from app.services.command_transactions import CommandBusyError, execute_bounded_command
from app.services.system_command_audit import audit_system_refusal

logger = logging.getLogger(__name__)


class CommittedRefusal(Exception):
    """A refusal whose staged writes commit before it is answered."""


def lock_catalog(db: Session | Connection, key: int) -> None:
    """Take the transaction lock every write to one global catalog holds."""
    db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})


def run_global_command[ResultT](
    db: Session,
    actor: Principal | Literal["credential"],
    *,
    handler: Callable[[float], ResultT],
    audit_operation: str | None = None,
    serializer: Callable[[], None] | None = None,
    errors: AbstractContextManager[object] = nullcontext(),
    identity_errors: bool = False,
    commit_refusal: bool = False,
) -> ResultT:
    """Run one global write, with the handler staging any audit rows.

    A principal must have admitted platform-admin authority. With "credential",
    the handler verifies any credential or proof supplied by the caller.
    The audit operation names an attempted platform write in a system refusal row.
    """

    def stage(deadline: float) -> ResultT | CommittedRefusal:
        try:
            return handler(deadline)
        except CommittedRefusal as refusal:
            if not commit_refusal:
                raise
            return refusal

    audit: AbstractContextManager[object]
    if actor == "credential":
        audit = nullcontext()
    elif audit_operation is None:
        raise ValueError("A platform command names its audit operation")
    else:
        audit = audit_system_refusal(db, actor, audit_operation)
    with errors, audit:
        if actor != "credential":
            require_platform_admin(actor)
            if actor.credential_type == "delegated":
                raise HTTPException(status_code=401, detail={"code": "credential_revoked"})
        try:
            outcome = execute_bounded_command(db, stage, serializer=serializer)
        except (CommandBusyError, SQLAlchemyError) as exc:
            if not identity_errors:
                raise
            if isinstance(exc, CommandBusyError):
                raise AuthServiceBusy() from None
            logger.exception("A credential command failed in the identity store")
            raise auth_service_unavailable() from None
        if isinstance(outcome, CommittedRefusal):
            raise outcome
        return outcome
