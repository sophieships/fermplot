"""Audit log read and verification endpoints."""

from __future__ import annotations

import csv
import json
from datetime import datetime
from io import StringIO

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Query as SAQuery
from sqlalchemy.orm import Session

from app.core.auth import require_auth
from app.core.authorization import (
    active_workspace,
    require_platform_admin,
    require_workspace_admin,
)
from app.core.rate_limit import DATA_LIMIT, VERIFY_LIMIT, limiter
from app.db.database import get_db
from app.models.domain import AuditAction, AuditLog, TargetType
from app.schemas.audit import (
    AuditLogEntry,
    AuditLogListResponse,
    AuditLogVerifyResponse,
)
from app.schemas.auth import Principal

router = APIRouter()


def _verification_error_detail(exc: SQLAlchemyError) -> str:
    """Translate verification query failures into API error messages for administrators."""
    error_text = str(exc).lower()
    if (
        "audit_log_compute_hash" in error_text
        and "does not exist" in error_text
    ):
        return (
            "Audit verification infrastructure unavailable: database function "
            "'audit_log_compute_hash' is missing. Apply the audit-log migration."
        )
    return (
        f"Audit verification infrastructure unavailable: verification query failed"
        f" ({type(exc).__name__})."
    )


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
    """Serialize audit rows to CSV."""
    buffer = StringIO()
    writer = csv.DictWriter(
        buffer,
        fieldnames=[
            "id",
            "event_time",
            "actor",
            "action",
            "target_type",
            "target_id",
            "before_json",
            "after_json",
            "request_id",
            "ip_address",
            "user_agent",
            "workspace_id",
            "hash_version",
            "row_hash",
            "prev_hash",
        ],
    )
    writer.writeheader()
    for log in logs:
        writer.writerow(
            {
                "id": log.id,
                "event_time": log.event_time.isoformat(),
                "actor": log.actor,
                "action": log.action,
                "target_type": log.target_type,
                "target_id": log.target_id or "",
                "before_json": json.dumps(log.before_json, sort_keys=True)
                if log.before_json is not None
                else "",
                "after_json": json.dumps(log.after_json, sort_keys=True)
                if log.after_json is not None
                else "",
                "request_id": log.request_id or "",
                "ip_address": log.ip_address or "",
                "user_agent": log.user_agent or "",
                "workspace_id": str(log.workspace_id) if log.workspace_id else "",
                "hash_version": log.hash_version,
                "row_hash": log.row_hash,
                "prev_hash": log.prev_hash or "",
            }
        )
    return buffer.getvalue()


@router.get(
    "/audit-logs",
    response_model=AuditLogListResponse,
    dependencies=[Depends(require_platform_admin)],
)
@limiter.limit(DATA_LIMIT)
async def get_audit_logs(
    request: Request,
    actor_filter: str | None = Query(None, alias="actor"),
    action: AuditAction | None = Query(None),
    target_type: TargetType | None = Query(None),
    target_id: str | None = Query(None),
    from_date: datetime | None = Query(None),
    to_date: datetime | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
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
async def get_workspace_audit_logs(
    request: Request,
    actor_filter: str | None = Query(None, alias="actor"),
    action: AuditAction | None = Query(None),
    target_type: TargetType | None = Query(None),
    target_id: str | None = Query(None),
    from_date: datetime | None = Query(None),
    to_date: datetime | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    response_format: str | None = Query(None, alias="format"),
    actor: Principal = Depends(require_workspace_admin),
    db: Session = Depends(get_db),
):
    """List only active-workspace v2 audit rows without chain-proof claims."""
    workspace = active_workspace(actor)
    base_query = _apply_filters(
        db.query(AuditLog).filter(
            AuditLog.workspace_id == workspace.id,
            AuditLog.hash_version == 2,
        ),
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


@router.get(
    "/audit-logs/verify",
    response_model=AuditLogVerifyResponse,
    dependencies=[Depends(require_platform_admin)],
)
@limiter.limit(VERIFY_LIMIT)
async def verify_audit_logs(
    request: Request,
    from_id: int | None = Query(None, ge=1),
    limit: int = Query(1000, ge=1, le=10000),
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Verify the immutable audit hash chain over a bounded row range."""
    _require_admin(actor)

    start_id = from_id or 1
    try:
        previous_row_hash = db.execute(
            text(
                """
                SELECT row_hash
                FROM audit_logs
                WHERE id < :start_id
                ORDER BY id DESC
                LIMIT 1
                """
            ),
            {"start_id": start_id},
        ).scalar_one_or_none()

        rows = (
            db.execute(
                text(
                    """
                SELECT
                    id,
                    row_hash,
                    prev_hash,
                    hash_version,
                    CASE hash_version
                        WHEN 1 THEN audit_log_compute_hash(
                            event_time,
                            actor,
                            action,
                            target_type,
                            target_id,
                            before_json,
                            after_json,
                            request_id,
                            ip_address,
                            user_agent,
                            prev_hash
                        )
                        WHEN 2 THEN audit_log_compute_hash_v2(
                            event_time,
                            actor,
                            action,
                            target_type,
                            target_id,
                            before_json,
                            after_json,
                            request_id,
                            ip_address,
                            user_agent,
                            workspace_id,
                            prev_hash
                        )
                        ELSE NULL
                    END AS expected_hash
                FROM audit_logs
                WHERE id >= :start_id
                ORDER BY id ASC
                LIMIT :limit
                """
                ),
                {"start_id": start_id, "limit": limit},
            )
            .mappings()
            .all()
        )
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=500,
            detail=_verification_error_detail(exc),
        ) from exc

    if not rows:
        return AuditLogVerifyResponse(valid=True, checked=0, first_id=None, last_id=None)

    first_id_checked = rows[0]["id"]

    for checked, row in enumerate(rows, start=1):
        expected_hash = row["expected_hash"]
        if expected_hash is None or row["row_hash"] != expected_hash:
            return AuditLogVerifyResponse(
                valid=False,
                checked=checked,
                first_id=first_id_checked,
                last_id=row["id"],
                broken_at_id=row["id"],
                expected_hash=expected_hash,
                actual_hash=row["row_hash"],
            )

        # Chain-link checks: actual_hash = stored prev_hash (the link value
        # being compared, not the row's own hash).
        if previous_row_hash is None:
            if row["prev_hash"] is not None:
                return AuditLogVerifyResponse(
                    valid=False,
                    checked=checked,
                    first_id=first_id_checked,
                    last_id=row["id"],
                    broken_at_id=row["id"],
                    expected_hash=None,
                    actual_hash=row["prev_hash"],
                )
        elif row["prev_hash"] != previous_row_hash:
            return AuditLogVerifyResponse(
                valid=False,
                checked=checked,
                first_id=first_id_checked,
                last_id=row["id"],
                broken_at_id=row["id"],
                expected_hash=previous_row_hash,
                actual_hash=row["prev_hash"],
            )

        previous_row_hash = row["row_hash"]

    return AuditLogVerifyResponse(
        valid=True,
        checked=len(rows),
        first_id=first_id_checked,
        last_id=rows[-1]["id"],
    )
