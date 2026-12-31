"""Read-only database budgets for retained calculations and previews."""

from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass

from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.db.transaction_budget import transaction_budget
from app.services.retained_publication import PreparationGuard


@dataclass(frozen=True, slots=True)
class SnapshotBudget:
    wall_seconds: float
    statement_ms: int
    lock_ms: int
    row_limit: int
    count_before_extraction: bool


@contextmanager
def scientific_snapshot(
    bind: Engine,
    guard: PreparationGuard,
    budget: SnapshotBudget,
) -> Generator[Session]:
    try:
        with bind.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
            with (
                connection.begin(),
                transaction_budget(
                    connection,
                    timeout_ms=max(int(budget.wall_seconds * 1000), 1),
                    lock_timeout_ms=budget.lock_ms,
                    statement_timeout_ms=budget.statement_ms,
                ),
            ):
                connection.execute(text("SET TRANSACTION READ ONLY"))
                guard.register_backend(connection)
                with Session(connection, autoflush=False) as db:
                    yield db
    finally:
        guard.clear_backend()
