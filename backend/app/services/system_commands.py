"""Internal scoped commands issued by the system identity."""

from functools import partial
from uuid import UUID

from sqlalchemy.orm import Session

from app.kernel.system_identity import SYSTEM_REFRESH_OPERATION
from app.schemas.experiment_responses import SystemRefreshRequest
from app.services.command_receipts import CommandOutcome, CommandRequest, run_system_command
from app.services.response_jobs import check_recompute_visibility, prepare_system_refresh


def execute_system_command(
    db: Session, *, workspace_id: UUID, experiment_id: UUID, refresh: SystemRefreshRequest
) -> CommandOutcome:
    """Refresh selected stale responses in the workspace that owns the experiment."""
    body = refresh.model_dump(mode="json")
    body["run_ids"].sort()
    body["spec_version_ids"].sort()
    request = CommandRequest(
        operation=SYSTEM_REFRESH_OPERATION,
        idempotency_key=None,
        path={"experiment_id": str(experiment_id)},
        body=body,
    )
    return run_system_command(
        db,
        workspace_id=workspace_id,
        request=request,
        prepare=partial(prepare_system_refresh, db, workspace_id, experiment_id, request),
        check_visibility=partial(check_recompute_visibility, db, workspace_id, experiment_id, body),
    )
