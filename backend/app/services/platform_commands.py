"""Global writes run under the command budget with admitted platform-admin authority."""

from __future__ import annotations

from collections.abc import Callable

from fastapi import HTTPException
from sqlalchemy import Connection, text
from sqlalchemy.orm import Session

from app.core.authorization import require_platform_admin
from app.schemas.auth import Principal
from app.services.command_transactions import execute_bounded_command
from app.services.system_command_audit import audit_system_refusal


def lock_catalog(db: Session | Connection, key: int) -> None:
    """Take the transaction lock every write to one global catalogue holds."""
    db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})


def execute_platform_command[ResultT](
    db: Session,
    *,
    actor: Principal,
    operation: str,
    handler: Callable[[float], ResultT],
    serializer: Callable[[], None] | None = None,
) -> ResultT:
    """Run ``handler`` using the actor's admitted platform roles and commit it once.

    The command stages its audit row with its change. ``serializer`` takes the
    consumer's own lock so commands that use it run one after the other.

    Raises:
        CommandBusyError: A lock or statement timeout, a deadlock or the budget ended it.
        HTTPException: The credential or platform role does not cover the command.
    """
    with audit_system_refusal(db, actor, operation):
        require_platform_admin(actor)
        if actor.credential_type == "delegated":
            raise HTTPException(status_code=401, detail={"code": "credential_revoked"})
        return execute_bounded_command(db, handler, serializer=serializer)
