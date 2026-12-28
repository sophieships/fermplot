"""Audit recording for completed run and experiment export downloads."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID

from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session

from app.models.domain import AuditAction, TargetType
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from app.services.command_transactions import execute_bounded_command


def record_export_audit(
    bind: Engine | Connection,
    *,
    request: object,
    actor: object,
    target_type: TargetType,
    target_id: str,
    workspace_id: UUID,
    parameters: Mapping[str, Any],
) -> None:
    """Commit one export audit row in a bounded transaction after export preparation."""
    ctx = AuditContext.from_request(request, actor)
    with Session(bind.engine) as audit_db:
        execute_bounded_command(
            audit_db,
            lambda _deadline: log_event(
                audit_db,
                ctx=ctx,
                action=AuditAction.EXPORT,
                target_type=target_type,
                target_id=target_id,
                after=parameters,
                workspace_id=workspace_id,
            ),
        )
