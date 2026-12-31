from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from app.api.admission import get_scientific_db
from app.api.command_routes import run_command
from app.api.refusals import TEXT, coded_refusal, refusal_responses
from app.auth import (
    active_workspace,
    require_auth,
    require_idempotency_key,
    require_workspace_scientist,
    require_workspace_viewer,
)
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.schemas.auth import Principal
from app.schemas.runs import RunCommandReceiptRead
from app.schemas.seed_links import SeedLinkChange, SeedTrain
from app.services.command_receipts import command_body
from app.services.run_commands import visible_run
from app.services.seed_links import SEED_CONFLICT, change_seed_links, read_seed_train

router = APIRouter(dependencies=[Depends(require_auth)])


@router.get("/seed-links", dependencies=[Depends(require_workspace_viewer)])
@limiter.limit(DATA_LIMIT)
def get_seed_links(
    request: Request,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> SeedTrain:
    """Return the workspace's transfers and run labels, including archived stages."""
    return read_seed_train(db, active_workspace(actor).id)


@router.post(
    "/runs/{run_id}/seed-links",
    dependencies=[Depends(require_workspace_scientist)],
    responses={
        **refusal_responses(404, "No visible target", coded_refusal("not_found")),
        **refusal_responses(409, "Seed link conflict", coded_refusal(SEED_CONFLICT, message=TEXT)),
    },
)
@limiter.limit(WRITE_LIMIT)
def edit_seed_links(
    request: Request,
    response: Response,
    run_id: UUID,
    change: SeedLinkChange,
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
) -> RunCommandReceiptRead:
    """Add a batch of transfers or remove one link touching the addressed run."""
    return run_command(
        request,
        response,
        db,
        actor,
        key,
        operation="run.seed_links.edit",
        target=("run_id", run_id),
        minimum_role="scientist",
        visible=visible_run,
        body=command_body(change),
        handler=lambda context, scoped_id: change_seed_links(db, context, scoped_id, change),
    )
