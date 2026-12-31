"""Initial run records shared by uploads and setup-based drafts."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.run_status import RunStatus
from app.models.domain import Run
from app.models.run_events import OperationMode
from app.services.command_receipts import CommandContext
from app.services.run_commands import person_origin, refuse_organism, require_active_code
from app.services.run_discovery import failed_drop_draft


def taken_names(db: Session, workspace_id: UUID, names: set[str]) -> set[str]:
    """Return which of ``names`` a run of the workspace already has."""
    return set(
        db.scalars(
            select(Run.name).where(
                Run.workspace_id == workspace_id, Run.name.in_(names), ~failed_drop_draft()
            )
        )
    )


def create_draft(
    db: Session,
    *,
    workspace_id: UUID,
    name: str,
    timezone: str | None,
    run_metadata: dict[str, object],
) -> Run:
    """Start a draft before any file attachment or setup declarations."""
    run = Run(
        workspace_id=workspace_id,
        name=name,
        status=RunStatus.DRAFT,
        timezone=timezone,
        run_metadata=run_metadata,
    )
    db.add(run)
    db.flush()
    return run


def apply_draft_identity(
    db: Session,
    context: CommandContext,
    run: Run,
    organism_code: str | None,
    strain: str | None,
    mode: str | None,
) -> None:
    refuse_organism(db, run, {"organism_code": organism_code, "strain": strain})
    run.organism_code = organism_code
    run.strain = strain
    if mode is not None:
        require_active_code(db, OperationMode, mode, "operation_mode_unavailable")
        run.operation_mode = mode
        run.operation_mode_origin = person_origin(context)
