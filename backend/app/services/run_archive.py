"""Archive runs with their audit snapshots."""

from fastapi import Request
from sqlalchemy.orm import Session
from app.models.domain import AuditAction, Run, TargetType
from app.schemas.auth import Principal
from app.schemas.runs import ARCHIVED_RUN_STATUS, RunUpdate
from app.services.audit import log_event, warn_if_audit_not_staged
from app.services.audit_context import AuditContext


# Fields the server sets in response to a patched one, which the patch schema
# therefore does not name but the audit snapshot still has to carry.
RUN_AUDIT_SERVER_FIELDS = ("origin_kind",)


def _run_audit_payload(run: Run) -> dict:
    # Keyed on the patch schema so a newly patchable field cannot fall out of the audit
    # snapshot, plus the fields the server derives from one.
    return {
        field_name: getattr(run, field_name)
        for field_name in (*RunUpdate.model_fields, *RUN_AUDIT_SERVER_FIELDS)
    }


def _archive_run(db: Session, run: Run, request: Request, actor: Principal, reason: str | None):
    """Archive a run and record the deletion audit event."""
    if run.status == ARCHIVED_RUN_STATUS:
        # No state change, so no audit row: before == after would claim a mutation that
        # never ran.
        return None

    # `archive_reason` on both sides so before and after have the same shape.
    before = {**_run_audit_payload(run), "archive_reason": None}
    run.status = ARCHIVED_RUN_STATUS
    db.flush()

    ctx = AuditContext.from_request(request, actor)
    audited = log_event(
        db,
        ctx=ctx,
        action=AuditAction.DELETE,
        target_type=TargetType.RUN,
        target_id=str(run.id),
        before=before,
        after={**_run_audit_payload(run), "archive_reason": reason},
        workspace_id=run.workspace_id,
    )
    warn_if_audit_not_staged(
        audited,
        action=AuditAction.DELETE,
        target_type=TargetType.RUN,
        target_id=str(run.id),
        operation="archive_run",
        details={"workspace_id": str(run.workspace_id)},
    )
    db.commit()
    return None
