"""Attribution for system commands refused before a receipt could commit."""

import logging
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import replace

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.system_identity import is_system_principal
from app.kernel.refusals import Refusal
from app.models.domain import AuditAction, TargetType, Workspace
from app.schemas.auth import Principal
from app.services.audit import stage_required_audit
from app.services.audit_context import AuditContext
from app.services.command_transactions import CommandBusyError, execute_bounded_command

logger = logging.getLogger(__name__)


@contextmanager
def audit_system_refusal(
    db: Session, actor: Principal, operation: str, *, cause: object = None
) -> Generator[None]:
    """Persist a system refusal in a bounded transaction after discarding the attempt."""
    try:
        yield
    except (HTTPException, Refusal) as exc:
        if is_system_principal(actor):
            db.rollback()
            workspace = actor.active_workspace
            detail = exc.detail
            payload = {
                "operation": operation,
                "code": detail.get("code") if isinstance(detail, dict) else detail,
            }
            if cause is not None:
                payload["cause"] = cause
            if workspace is not None:
                payload["workspace_id"] = str(workspace.id)

            def record(_deadline: float) -> None:
                workspace_id = (
                    db.scalar(
                        select(Workspace.id)
                        .where(Workspace.id == workspace.id)
                        .with_for_update(read=True, key_share=True)
                    )
                    if workspace is not None
                    else None
                )
                stage_required_audit(
                    db,
                    ctx=replace(AuditContext.system(), principal_id=actor.id),
                    action=AuditAction.REFUSE,
                    target_type=TargetType.SYSTEM_COMMAND,
                    target_id=str(actor.id),
                    after=payload,
                    workspace_id=workspace_id,
                )

            try:
                try:
                    execute_bounded_command(db, record)
                except CommandBusyError:
                    execute_bounded_command(db, record)
            except Exception as audit_error:  # noqa: BLE001 - preserve the caller's refusal
                logger.exception("Failed to audit refused system command %s", operation)
                exc.add_note(
                    f"Refusal audit failed for {operation} ({type(audit_error).__name__})."
                )
        raise
