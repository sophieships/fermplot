"""Bounded command transactions and their contention refusal."""

from collections.abc import Callable, Generator
from contextlib import contextmanager

from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.env import env_int
from app.db.transaction_budget import TransactionBudgetExceeded, transaction_budget
from app.kernel.database_waits import is_bounded_wait_error
from app.kernel.refusals import Refusal, RefusalKind

DEFAULT_LOCK_TIMEOUT_MS = 5_000
DEFAULT_STATEMENT_TIMEOUT_MS = 15_000
_DEADLOCK_SQLSTATE = "40P01"


class CommandBusyError(Refusal):
    """The command hit its lock or statement timeout, or lost a deadlock, and was rolled back."""

    def __init__(self, message: str | None = None) -> None:
        super().__init__(
            RefusalKind.BUSY, "command_busy", text=message, headers={"Retry-After": "1"}
        )


class InputsChanged(Refusal):
    """The command's prepared inputs changed before publication."""

    def __init__(self) -> None:
        super().__init__(RefusalKind.BUSY, "inputs_changed", headers={"Retry-After": "1"})


def command_lock_timeout_ms() -> int:
    """Return the per-command ``lock_timeout`` from ``COMMAND_LOCK_TIMEOUT_MS``."""
    return env_int(
        "COMMAND_LOCK_TIMEOUT_MS",
        default=DEFAULT_LOCK_TIMEOUT_MS,
        minimum=0,
        blank="default",
        invalid="must be an integer number of milliseconds",
        below_minimum="must be positive",
    )


def command_statement_timeout_ms() -> int:
    """Return the total command budget from ``COMMAND_STATEMENT_TIMEOUT_MS``."""
    return env_int(
        "COMMAND_STATEMENT_TIMEOUT_MS",
        default=DEFAULT_STATEMENT_TIMEOUT_MS,
        minimum=0,
        blank="default",
        invalid="must be an integer number of milliseconds",
        below_minimum="must be positive",
    )


def is_command_busy_error(exc: BaseException) -> bool:
    """Return whether a failure is one the command budget answers as ``command_busy``."""
    if isinstance(exc, TransactionBudgetExceeded):
        return True
    return isinstance(exc, DBAPIError) and (
        is_bounded_wait_error(exc) or getattr(exc.orig, "sqlstate", None) == _DEADLOCK_SQLSTATE
    )


@contextmanager
def command_budget(db: Session, operation: str | None) -> Generator[float]:
    """Bound one command transaction by the command budget and yield its deadline.

    Every failure rolls the transaction back; a lock or statement timeout, a deadlock or
    an exhausted budget is re-raised as ``command_busy``.

    No statement starts after the deadline. One already running may outlast it by a tenth
    of the budget, at most a second, so the limits are not sent before every statement.

    Raises:
        CommandBusyError: A lock or statement timeout or a deadlock ended the transaction.
    """
    budget_ms = command_statement_timeout_ms()
    try:
        with transaction_budget(
            db.connection(),
            timeout_ms=budget_ms,
            lock_timeout_ms=command_lock_timeout_ms(),
            max_overrun_ms=min(budget_ms // 10, 1_000),
        ) as deadline:
            yield deadline
    except (DBAPIError, TransactionBudgetExceeded) as exc:
        db.rollback()
        if is_command_busy_error(exc):
            raise CommandBusyError(operation) from exc
        raise
    except BaseException:
        db.rollback()
        raise


def execute_bounded_command[ResultT](
    db: Session,
    handler: Callable[[float], ResultT],
    *,
    serializer: Callable[[], None] | None = None,
) -> ResultT:
    """Run ``handler`` in one transaction under the command budget and commit it once.

    ``handler`` receives the budget's ``monotonic()`` deadline and stages every row the
    command writes; no receipt is written. ``serializer`` runs first and must take a
    transaction-scoped lock such as ``pg_advisory_xact_lock``; a session-level advisory
    lock outlives the commit and blocks every later command.

    Raises:
        CommandBusyError: A lock or statement timeout, a deadlock or the budget ended it.
    """
    with command_budget(db, None) as deadline:
        if serializer is not None:
            serializer()
        result = handler(deadline)
        db.commit()
    return result
