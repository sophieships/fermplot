"""Global writes run under the command budget and live platform-admin authority."""

from __future__ import annotations

from collections.abc import Callable

from sqlalchemy import Connection, text
from sqlalchemy.orm import Session

from app.core.authorization import (
    assert_command_credential_current,
    assert_live_platform_admin,
    reject_system_principal,
)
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
    """Run ``handler`` under live platform-admin authority and commit it once.

    The command stages its audit row with its change. ``serializer`` takes the
    consumer's own lock before any authority row is locked, so two commands that pass
    the same one run one after the other and the second re-checks the first's committed
    authority.

    Raises:
        CommandBusyError: A lock or statement timeout, a deadlock or the budget ended it.
        HTTPException: The credential is revoked (401) or the grant is gone (403).
    """

    def authorized(deadline: float) -> ResultT:
        assert_live_platform_admin(db, actor)
        result = handler(deadline)
        db.flush()
        assert_command_credential_current(db, actor)
        return result

    with audit_system_refusal(db, actor, operation):
        reject_system_principal(actor)
        return execute_bounded_command(db, authorized, serializer=serializer)
