"""Read, add, and remove stated additions of a run solution."""

from collections.abc import Iterable
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from app.core.authorization import workspace_not_found
from app.core.clock import transaction_now
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import AuditAction, Run, RunSolution, RunSolutionAddition, TargetType
from app.schemas.run_solutions import AdditionDeclare, RunSolutionAdditionRead
from app.services.audit import stage_required_audit
from app.services.balance.run_facts.terms import amount_basis, strengths_on_basis
from app.services.command_receipts import CommandContext, CommandResult
from app.services.run_commands import locked_run
from app.services.run_data_revisions import bump_run_data_revisions
from app.services.solution_recipes import locked_solutions, recipe_catalogs, solution_declaration
from app.services.solution_strengths import (
    SOLUTION_DENSITY_MISSING,
    SolutionRefused,
    Strengths,
    solution_strengths,
)
from app.services.unit_resolution import UnitResolver, load_unit_resolver

ADDITION_INVALID = "addition_invalid"
SOLUTION_HAS_CHANNEL = "solution_has_channel"


def addition_read(row: RunSolutionAddition) -> RunSolutionAdditionRead:
    """Return a stored addition with its catalog unit symbol."""
    return RunSolutionAdditionRead(
        id=row.id,
        time_hours=row.time_hours,
        kind=row.kind,
        amount=row.amount,
        unit=row.unit.symbol,
        actor_name=row.actor_name,
        declared_at=row.declared_at,
    )


def require_additions_convert(
    additions: Iterable[RunSolutionAddition], strengths: Strengths, solution: str
) -> None:
    """Refuse strengths that cannot convert to a stored addition's basis."""
    for weighed in {amount_basis(row.unit) for row in additions}:
        assert weighed is not None
        strengths_on_basis(solution, weighed, strengths)


def _invalid(field: str, message: str) -> Refusal:
    return Refusal(RefusalKind.INVALID, ADDITION_INVALID, message=message, field=field)


def _require_solution(rows: dict[UUID, RunSolution], solution_id: UUID) -> RunSolution:
    solution = rows.get(solution_id)
    if solution is None:
        raise workspace_not_found()
    return solution


def _require_basis(
    db: Session,
    rows: dict[UUID, RunSolution],
    solution: RunSolution,
    resolver: UnitResolver,
    weighed: bool,
) -> None:
    recipes = {key: solution_declaration(row) for key, row in rows.items()}
    units, catalog = recipe_catalogs(db, recipes, resolver)
    try:
        built = solution_strengths(solution.id, recipes, units, catalog)
        strengths_on_basis(solution.name, weighed, built)
    except SolutionRefused as error:
        if error.code == SOLUTION_DENSITY_MISSING:
            raise _invalid("unit", str(error)) from error
    except Refusal:
        # Reads report recipe failures from catalog drift independently of additions.
        return


def _result(
    db: Session,
    context: CommandContext,
    run: Run,
    row: RunSolutionAddition,
    action: AuditAction,
) -> CommandResult:
    evidence = {**addition_read(row).model_dump(mode="json"), "solution_id": str(row.solution_id)}
    created = action == AuditAction.CREATE
    stage_required_audit(
        db,
        ctx=context.audit,
        action=action,
        target_type=TargetType.RUN_SOLUTION_ADDITION,
        target_id=str(row.id),
        before=None if created else evidence,
        after=evidence if created else None,
        workspace_id=run.workspace_id,
    )
    (revision,) = bump_run_data_revisions(db, workspace_id=run.workspace_id, run_ids=[run.id])
    return CommandResult(
        status_code=201 if created else 200,
        result_kind="run_solution_addition",
        result_id=row.id,
        record_revision=revision.data_revision,
        context_revision=None,
    )


def add_addition(
    db: Session, context: CommandContext, run_id: UUID, solution_id: UUID, addition: AdditionDeclare
) -> CommandResult:
    """Store a stated addition and move the run's data revision once."""
    run = locked_run(db, context, run_id)
    rows = locked_solutions(db, run)
    solution = _require_solution(rows, solution_id)
    if solution.channel_metric_id is not None:
        raise Refusal(
            RefusalKind.CONFLICT,
            SOLUTION_HAS_CHANNEL,
            message=f"Solution {solution.name!r} uses a channel and takes no stated additions.",
        )
    if addition.amount <= 0:
        raise _invalid("amount", "An addition's amount must be above 0.")
    resolver = load_unit_resolver(db)
    unit = resolver.resolve(addition.unit).unit
    if unit is None or (weighed := amount_basis(unit)) is None:
        raise _invalid("unit", f"{addition.unit!r} is not a unit of mass or volume.")
    _require_basis(db, rows, solution, resolver, weighed)
    row = RunSolutionAddition(
        id=uuid4(),
        solution_id=solution.id,
        run_id=run.id,
        time_hours=addition.time_hours,
        kind=addition.effective_kind,
        amount=addition.amount,
        unit=unit,
        principal_id=context.actor.id,
        actor_name=context.audit.actor_name,
        declared_at=transaction_now(db),
    )
    db.add(row)
    return _result(db, context, run, row, AuditAction.CREATE)


def remove_addition(
    db: Session, context: CommandContext, run_id: UUID, solution_id: UUID, addition_id: UUID
) -> CommandResult:
    """Remove a stated addition and move the run's data revision once."""
    run = locked_run(db, context, run_id)
    solution = _require_solution(locked_solutions(db, run), solution_id)
    row = next((item for item in solution.additions if item.id == addition_id), None)
    if row is None:
        raise workspace_not_found()
    db.delete(row)
    return _result(db, context, run, row, AuditAction.DELETE)
