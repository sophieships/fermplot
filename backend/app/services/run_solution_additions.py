"""Read stated additions of a run solution."""

from app.models.domain import RunSolutionAddition
from app.schemas.run_solutions import RunSolutionAdditionRead


def addition_read(row: RunSolutionAddition) -> RunSolutionAdditionRead:
    """Return a stored addition with its catalog unit symbol."""
    return RunSolutionAdditionRead(
        id=row.id,
        time_hours=row.time_hours,
        amount=row.amount,
        unit=row.unit.symbol,
        actor_name=row.actor_name,
        declared_at=row.declared_at,
    )
