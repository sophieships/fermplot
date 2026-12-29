"""Audit log read endpoints."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import AbstractContextManager, nullcontext
from datetime import datetime
from io import StringIO
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import literal, tuple_
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Query as SAQuery
from sqlalchemy.orm import Session

from app.auth import (
    active_workspace,
    require_platform_admin,
    require_workspace_admin,
)
from app.core.digests import UTF8_COMPACT, canonical_bytes
from app.core.listing import Offset
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db
from app.models.domain import AuditAction, AuditLog, ChangeReason, TargetType
from app.schemas.audit import AuditLogEntry, AuditLogListResponse
from app.schemas.auth import Principal
from app.services.audit import AUDIT_EXPORT_FIELDS, audit_log_export_payload
from app.services.csv_safety import SafeCsvWriter
from app.services.export_audit import record_export_audit

router = APIRouter()

DEFAULT_AUDIT_LIMIT = 50
AUDIT_EXPORT_BATCH_SIZE = 500
_EXPORT_RESPONSES: dict[int | str, dict[str, object]] = {
    200: {
        "content": {
            "text/csv": {"schema": {"type": "string"}},
            "application/x-ndjson": {"schema": {"type": "string"}},
        }
    }
}


def _apply_filters(
    query: SAQuery[AuditLog],
    *,
    actor: str | None,
    action: AuditAction | None,
    target_type: TargetType | None,
    target_id: str | None,
    change_reason: ChangeReason | None,
    from_date: datetime | None,
    to_date: datetime | None,
) -> SAQuery[AuditLog]:
    """Apply exact-match and date filters to an audit query."""
    if actor not in (None, ""):
        query = query.filter(AuditLog.actor == actor)
    if action is not None:
        query = query.filter(AuditLog.action == action)
    if target_type is not None:
        query = query.filter(AuditLog.target_type == TargetType(target_type).value)
    if target_id not in (None, ""):
        query = query.filter(AuditLog.target_id == target_id)
    if change_reason is not None:
        query = query.filter(AuditLog.change_reason == ChangeReason(change_reason).value)
    if from_date:
        query = query.filter(AuditLog.event_time >= from_date)
    if to_date:
        query = query.filter(AuditLog.event_time <= to_date)
    return query


def _filtered_query(
    db: Session,
    *,
    workspace_id: UUID | None,
    actor: str | None,
    action: AuditAction | None,
    target_type: TargetType | None,
    target_id: str | None,
    change_reason: ChangeReason | None,
    from_date: datetime | None,
    to_date: datetime | None,
) -> SAQuery[AuditLog]:
    query = db.query(AuditLog)
    if workspace_id is not None:
        query = query.filter(AuditLog.workspace_id == workspace_id)
    return _apply_filters(
        query,
        actor=actor,
        action=action,
        target_type=target_type,
        target_id=target_id,
        change_reason=change_reason,
        from_date=from_date,
        to_date=to_date,
    )


def _iter_export_batches(
    db: Session,
    *,
    bind: Engine | None,
    workspace_id: UUID | None,
    actor: str | None,
    action: AuditAction | None,
    target_type: TargetType | None,
    target_id: str | None,
    change_reason: ChangeReason | None,
    from_date: datetime | None,
    to_date: datetime | None,
    limit: int | None,
    offset: int,
    exclude_id: int | None = None,
) -> Iterator[list[AuditLog]]:
    """Yield ordered audit rows in short per-batch sessions, or one bounded page with limit."""
    batch_size = AUDIT_EXPORT_BATCH_SIZE

    def _query(session: Session) -> SAQuery[AuditLog]:
        ordered = _filtered_query(
            session,
            workspace_id=workspace_id,
            actor=actor,
            action=action,
            target_type=target_type,
            target_id=target_id,
            change_reason=change_reason,
            from_date=from_date,
            to_date=to_date,
        )
        if exclude_id is not None:
            ordered = ordered.filter(AuditLog.id != exclude_id)
        return ordered.order_by(AuditLog.event_time.desc(), AuditLog.id.desc())

    def _open_session() -> AbstractContextManager[Session]:
        return Session(bind) if bind is not None else nullcontext(db)

    if limit is not None:
        with _open_session() as stream_db:
            rows = _query(stream_db).offset(offset).limit(limit).all()
        if rows:
            yield rows
        return

    cursor: tuple[datetime, int] | None = None
    first_batch = True
    while True:
        with _open_session() as stream_db:
            ordered = _query(stream_db)
            if cursor is not None:
                page = ordered.filter(
                    tuple_(AuditLog.event_time, AuditLog.id)
                    < tuple_(literal(cursor[0]), literal(cursor[1]))
                )
            elif first_batch and offset > 0:
                page = ordered.offset(offset)
            else:
                page = ordered
            first_batch = False
            batch = page.limit(batch_size).all()
        if not batch:
            return
        yield batch
        if len(batch) < batch_size:
            return
        last = batch[-1]
        cursor = (last.event_time, last.id)


def _stream_csv(batches: Iterator[list[AuditLog]]) -> Iterator[str]:
    """Stream audit rows to CSV with formula-safe cells."""
    buffer = StringIO()
    writer = SafeCsvWriter(buffer)
    writer.writerow(AUDIT_EXPORT_FIELDS)
    yield buffer.getvalue()
    buffer.seek(0)
    buffer.truncate(0)
    for batch in batches:
        for log in batch:
            payload = audit_log_export_payload(log)
            writer.writerow(payload[field] for field in AUDIT_EXPORT_FIELDS)
        chunk = buffer.getvalue()
        if chunk:
            yield chunk
            buffer.seek(0)
            buffer.truncate(0)


def _stream_jsonl(batches: Iterator[list[AuditLog]]) -> Iterator[bytes]:
    """Stream audit rows as newline-delimited JSON."""
    for batch in batches:
        lines = [
            canonical_bytes(audit_log_export_payload(log), UTF8_COMPACT) + b"\n" for log in batch
        ]
        if lines:
            yield b"".join(lines)


def _list_or_export_audit_logs(
    db: Session,
    *,
    request: Request,
    principal: Principal | None,
    workspace_id: UUID | None,
    filename_stem: str,
    actor: str | None,
    action: AuditAction | None,
    target_type: TargetType | None,
    target_id: str | None,
    change_reason: ChangeReason | None,
    from_date: datetime | None,
    to_date: datetime | None,
    limit: int | None,
    offset: int,
    response_format: Literal["csv", "jsonl"] | None,
) -> AuditLogListResponse | StreamingResponse:
    if response_format in ("csv", "jsonl"):
        raw_bind = db.get_bind() if hasattr(db, "get_bind") else None
        engine_bind = raw_bind if isinstance(raw_bind, Engine) else None
        if engine_bind is not None:
            # Release the request session before auditing and streaming.
            db.close()
        export_audit_id: int | None = None
        if engine_bind is not None and principal is not None:
            export_audit_id = record_export_audit(
                engine_bind,
                request=request,
                actor=principal,
                target_type=(
                    TargetType.WORKSPACE if workspace_id is not None else TargetType.SYSTEM_COMMAND
                ),
                target_id=str(workspace_id) if workspace_id is not None else filename_stem,
                workspace_id=workspace_id,
                parameters={
                    "format": response_format,
                    "filename": f"{filename_stem}.{response_format}",
                    "actor": actor,
                    "action": action.value if action is not None else None,
                    "target_type": target_type.value if target_type is not None else None,
                    "target_id": target_id,
                    "change_reason": change_reason.value if change_reason is not None else None,
                    "from_date": from_date.isoformat() if from_date is not None else None,
                    "to_date": to_date.isoformat() if to_date is not None else None,
                    "limit": limit,
                    "offset": offset,
                },
            )
        batches = _iter_export_batches(
            db,
            bind=engine_bind,
            workspace_id=workspace_id,
            actor=actor,
            action=action,
            target_type=target_type,
            target_id=target_id,
            change_reason=change_reason,
            from_date=from_date,
            to_date=to_date,
            limit=limit,
            offset=offset,
            exclude_id=export_audit_id,
        )
        if response_format == "csv":
            return StreamingResponse(
                _stream_csv(batches),
                media_type="text/csv; charset=utf-8",
                headers={"Content-Disposition": f'attachment; filename="{filename_stem}.csv"'},
            )
        return StreamingResponse(
            _stream_jsonl(batches),
            media_type="application/x-ndjson; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename_stem}.jsonl"'},
        )

    base_query = _filtered_query(
        db,
        workspace_id=workspace_id,
        actor=actor,
        action=action,
        target_type=target_type,
        target_id=target_id,
        change_reason=change_reason,
        from_date=from_date,
        to_date=to_date,
    )
    effective_limit = DEFAULT_AUDIT_LIMIT if limit is None else limit
    total = base_query.count()
    logs = (
        base_query.order_by(AuditLog.event_time.desc(), AuditLog.id.desc())
        .offset(offset)
        .limit(effective_limit)
        .all()
    )
    return AuditLogListResponse(
        total=total,
        logs=[AuditLogEntry.model_validate(log) for log in logs],
        has_more=offset + len(logs) < total,
    )


@router.get(
    "/audit-logs",
    response_model=AuditLogListResponse,
    dependencies=[Depends(require_platform_admin)],
    responses=_EXPORT_RESPONSES,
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
    limit: int | None = Query(None, ge=1, le=200),
    offset: Offset = 0,
    response_format: Literal["csv", "jsonl"] | None = Query(None, alias="format"),
    change_reason: Annotated[ChangeReason | None, Query()] = None,
    actor: Principal = Depends(require_platform_admin),
    db: Session = Depends(get_db),
) -> AuditLogListResponse | StreamingResponse:
    """List audit logs for administrators with filtering and export support."""
    return _list_or_export_audit_logs(
        db,
        request=request,
        principal=actor if isinstance(actor, Principal) else None,
        workspace_id=None,
        filename_stem="audit_logs",
        actor=actor_filter,
        action=action,
        target_type=target_type,
        target_id=target_id,
        change_reason=change_reason,
        from_date=from_date,
        to_date=to_date,
        limit=limit,
        offset=offset,
        response_format=response_format,
    )


@router.get(
    "/workspace-audit-logs",
    response_model=AuditLogListResponse,
    dependencies=[Depends(require_workspace_admin)],
    responses=_EXPORT_RESPONSES,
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
    limit: int | None = Query(None, ge=1, le=200),
    offset: Offset = 0,
    response_format: Literal["csv", "jsonl"] | None = Query(None, alias="format"),
    change_reason: Annotated[ChangeReason | None, Query()] = None,
    actor: Principal = Depends(require_workspace_admin),
    db: Session = Depends(get_db),
) -> AuditLogListResponse | StreamingResponse:
    """List the active workspace's audit rows."""
    workspace = active_workspace(actor)
    return _list_or_export_audit_logs(
        db,
        request=request,
        principal=actor,
        workspace_id=workspace.id,
        filename_stem="workspace_audit_logs",
        actor=actor_filter,
        action=action,
        target_type=target_type,
        target_id=target_id,
        change_reason=change_reason,
        from_date=from_date,
        to_date=to_date,
        limit=limit,
        offset=offset,
        response_format=response_format,
    )
