"""Read, declare, replace, and remove a run's solutions."""

from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.orm import Session

from app.api.command_routes import run_command
from app.api.refusals import TEXT, coded_refusal, coded_validation_responses, refusal_responses
from app.core.auth import require_auth
from app.core.authorization import (
    active_workspace,
    require_workspace_scientist,
    require_workspace_viewer,
)
from app.core.commands import require_idempotency_key
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.schemas.auth import Principal
from app.schemas.run_solutions import AdditionDeclare, RunSolutionDeclare, RunSolutionsResponse
from app.schemas.runs import RunCommandReceiptRead
from app.services.command_receipts import command_body
from app.services.run_commands import visible_run
from app.services.run_solution_additions import (
    ADDITION_INVALID,
    SOLUTION_HAS_CHANNEL,
    add_addition,
    remove_addition,
)
from app.services.run_solutions import (
    SOLUTION_IN_USE,
    SOLUTION_INVALID,
    declare_solution,
    read_solutions,
    remove_solution,
    replace_solution,
)

router = APIRouter(dependencies=[Depends(require_auth)])

_NOT_FOUND: dict[int | str, dict[str, object]] = {
    404: {"description": "No run in the active workspace has this id"}
}
_SOLUTION_NOT_FOUND = {
    404: {"description": "No run or solution in the active workspace has this id"}
}
_INVALID = coded_validation_responses(SOLUTION_INVALID, message=TEXT, field=TEXT)


@router.get(
    "/runs/{run_id}/solutions",
    response_model=RunSolutionsResponse,
    responses=_NOT_FOUND,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_run_solutions(
    request: Request,
    run_id: UUID,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> RunSolutionsResponse:
    """Return the run's declared solutions and the strengths each holds."""
    return read_solutions(db, active_workspace(actor).id, run_id)


@router.post(
    "/runs/{run_id}/solutions",
    response_model=RunCommandReceiptRead,
    status_code=status.HTTP_201_CREATED,
    responses={**_INVALID, **_NOT_FOUND},
    dependencies=[Depends(require_workspace_scientist)],
)
@limiter.limit(WRITE_LIMIT)
def declare_run_solution(
    request: Request,
    response: Response,
    run_id: UUID,
    declaration: RunSolutionDeclare,
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
) -> RunCommandReceiptRead:
    """Declare a solution and return its command receipt."""
    return run_command(
        request,
        response,
        db,
        actor,
        key,
        operation="run.solution.declare",
        target=("run_id", run_id),
        minimum_role="scientist",
        visible=visible_run,
        body=command_body(declaration),
        handler=lambda context, scoped_id: declare_solution(db, context, scoped_id, declaration),
    )


@router.put(
    "/runs/{run_id}/solutions/{solution_id}",
    response_model=RunCommandReceiptRead,
    responses={**_INVALID, **_SOLUTION_NOT_FOUND},
    dependencies=[Depends(require_workspace_scientist)],
)
@limiter.limit(WRITE_LIMIT)
def replace_run_solution(
    request: Request,
    response: Response,
    run_id: UUID,
    solution_id: UUID,
    declaration: RunSolutionDeclare,
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
) -> RunCommandReceiptRead:
    """Replace a solution's declaration while keeping its ID."""
    return run_command(
        request,
        response,
        db,
        actor,
        key,
        operation="run.solution.replace",
        target=("run_id", run_id),
        minimum_role="scientist",
        visible=visible_run,
        path={"solution_id": str(solution_id)},
        body=command_body(declaration),
        handler=lambda context, scoped_id: replace_solution(
            db, context, scoped_id, solution_id, declaration
        ),
    )


@router.delete(
    "/runs/{run_id}/solutions/{solution_id}",
    response_model=RunCommandReceiptRead,
    responses={
        **_SOLUTION_NOT_FOUND,
        **refusal_responses(
            409,
            "Another solution names this stock",
            coded_refusal(SOLUTION_IN_USE, message=TEXT, named_by={"type": "array", "items": TEXT}),
        ),
    },
    dependencies=[Depends(require_workspace_scientist)],
)
@limiter.limit(WRITE_LIMIT)
def remove_run_solution(
    request: Request,
    response: Response,
    run_id: UUID,
    solution_id: UUID,
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
) -> RunCommandReceiptRead:
    """Remove a solution that no other solution names."""
    return run_command(
        request,
        response,
        db,
        actor,
        key,
        operation="run.solution.remove",
        target=("run_id", run_id),
        minimum_role="scientist",
        visible=visible_run,
        path={"solution_id": str(solution_id)},
        handler=lambda context, scoped_id: remove_solution(db, context, scoped_id, solution_id),
    )


@router.post(
    "/runs/{run_id}/solutions/{solution_id}/additions",
    response_model=RunCommandReceiptRead,
    status_code=status.HTTP_201_CREATED,
    responses={
        **_SOLUTION_NOT_FOUND,
        **coded_validation_responses(ADDITION_INVALID, message=TEXT, field=TEXT),
        **refusal_responses(
            409,
            "The solution is delivered by its channel",
            coded_refusal(SOLUTION_HAS_CHANNEL, message=TEXT),
        ),
    },
    dependencies=[Depends(require_workspace_scientist)],
)
@limiter.limit(WRITE_LIMIT)
def add_run_solution_addition(
    request: Request,
    response: Response,
    run_id: UUID,
    solution_id: UUID,
    addition: AdditionDeclare,
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
) -> RunCommandReceiptRead:
    """Add a stated delivery amount to a solution."""
    return run_command(
        request,
        response,
        db,
        actor,
        key,
        operation="run.solution.addition.add",
        target=("run_id", run_id),
        minimum_role="scientist",
        visible=visible_run,
        path={"solution_id": str(solution_id)},
        body=addition.model_dump(mode="json", exclude_none=True),
        handler=lambda context, scoped_id: add_addition(
            db, context, scoped_id, solution_id, addition
        ),
    )


@router.delete(
    "/runs/{run_id}/solutions/{solution_id}/additions/{addition_id}",
    response_model=RunCommandReceiptRead,
    responses={
        404: {"description": "No run, solution or addition in the active workspace has this id"}
    },
    dependencies=[Depends(require_workspace_scientist)],
)
@limiter.limit(WRITE_LIMIT)
def remove_run_solution_addition(
    request: Request,
    response: Response,
    run_id: UUID,
    solution_id: UUID,
    addition_id: UUID,
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
) -> RunCommandReceiptRead:
    """Remove a stated delivery amount from a solution."""
    return run_command(
        request,
        response,
        db,
        actor,
        key,
        operation="run.solution.addition.remove",
        target=("run_id", run_id),
        minimum_role="scientist",
        visible=visible_run,
        path={"solution_id": str(solution_id), "addition_id": str(addition_id)},
        handler=lambda context, scoped_id: remove_addition(
            db, context, scoped_id, solution_id, addition_id
        ),
    )
