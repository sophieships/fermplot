"""Audit log read endpoints."""

from __future__ import annotations

from datetime import datetime
from io import StringIO

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Query as SAQuery
from sqlalchemy.orm import Session

from app.core.auth import require_auth
from app.core.authorization import (
    active_workspace,
    require_platform_admin,
    require_workspace_admin,
)
from app.core.listing import Offset
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db
from app.models.domain import AuditAction, AuditLog, TargetType
from app.schemas.audit import AuditLogEntry, AuditLogListResponse
from app.schemas.auth import Principal
from app.services.audit import AUDIT_EXPORT_FIELDS, audit_log_export_payload
from app.services.csv_safety import SafeCsvWriter

router = APIRouter()


def _require_admin(actor: Principal) -> None:
    """Reject non-admin principals."""
    if "admin" not in actor.roles:
        raise HTTPException(status_code=403, detail="Admin role required")


def _apply_filters(
    query: SAQuery,
    *,
    actor: str | None,
    action: AuditAction | None,
    target_type: TargetType | None,
    target_id: str | None,
    from_date: datetime | None,
    to_date: datetime | None,
) -> SAQuery:
    """Apply exact-match and date filters to an audit query."""
    if actor:
        query = query.filter(AuditLog.actor == actor)
    if action:
        query = query.filter(AuditLog.action == action)
    if target_type:
        query = query.filter(AuditLog.target_type == TargetType(target_type).value)
    if target_id:
        query = query.filter(AuditLog.target_id == target_id)
    if from_date:
        query = query.filter(AuditLog.event_time >= from_date)
    if to_date:
        query = query.filter(AuditLog.event_time <= to_date)
    return query


def _serialize_csv(logs: list[AuditLog]) -> str:
    """Serialize audit rows to CSV with formula-safe cells."""
    buffer = StringIO()
    writer = SafeCsvWriter(buffer)
    writer.writerow(AUDIT_EXPORT_FIELDS)
    for log in logs:
        payload = audit_log_export_payload(log)
        writer.writerow(payload[field] for field in AUDIT_EXPORT_FIELDS)
    return buffer.getvalue()


@router.get(
    "/audit-logs",
    response_model=AuditLogListResponse,
    dependencies=[Depends(require_platform_admin)],
)
@limiter.limit(DATA_LIMIT)
def get_audit_logs(
    request: Request,
    actor_filter: str | None = Query(None, alias="actor"),
    action: AuditAction | None = Query(None),
    target_type: TargetType | None = Query(None),
    target_id: str | None = Query(None),
    from_date: datetime | None = Query(None),
    to_date: datetime | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: Offset = 0,
    response_format: str | None = Query(None, alias="format"),
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """List audit logs for administrators with filtering and export support."""
    _require_admin(actor)

    base_query = _apply_filters(
        db.query(AuditLog),
        actor=actor_filter,
        action=action,
        target_type=target_type,
        target_id=target_id,
        from_date=from_date,
        to_date=to_date,
    )

    total = base_query.count()
    logs = (
        base_query.order_by(AuditLog.event_time.desc(), AuditLog.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )

    if response_format == "csv":
        csv_payload = _serialize_csv(logs)
        return StreamingResponse(
            iter([csv_payload]),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="audit_logs.csv"'},
        )

    return AuditLogListResponse(
        total=total,
        logs=[AuditLogEntry.model_validate(log) for log in logs],
        has_more=offset + len(logs) < total,
    )


@router.get(
    "/workspace-audit-logs",
    response_model=AuditLogListResponse,
    dependencies=[Depends(require_workspace_admin)],
)
@limiter.limit(DATA_LIMIT)
def get_workspace_audit_logs(
    request: Request,
    actor_filter: str | None = Query(None, alias="actor"),
    action: AuditAction | None = Query(None),
    target_type: TargetType | None = Query(None),
    target_id: str | None = Query(None),
    from_date: datetime | None = Query(None),
    to_date: datetime | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: Offset = 0,
    response_format: str | None = Query(None, alias="format"),
    actor: Principal = Depends(require_workspace_admin),
    db: Session = Depends(get_db),
):
    """List the active workspace's audit rows."""
    workspace = active_workspace(actor)
    base_query = _apply_filters(
        db.query(AuditLog).filter(AuditLog.workspace_id == workspace.id),
        actor=actor_filter,
        action=action,
        target_type=target_type,
        target_id=target_id,
        from_date=from_date,
        to_date=to_date,
    )
    total = base_query.count()
    logs = (
        base_query.order_by(AuditLog.event_time.desc(), AuditLog.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    if response_format == "csv":
        return StreamingResponse(
            iter([_serialize_csv(logs)]),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": 'attachment; filename="workspace_audit_logs.csv"'
            },
        )
    return AuditLogListResponse(
        total=total,
        logs=[AuditLogEntry.model_validate(log) for log in logs],
        has_more=offset + len(logs) < total,
    )

