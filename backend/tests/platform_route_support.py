"""Lock waits, refusals and budget clocks for platform command routes."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from time import monotonic, sleep

import pytest
from sqlalchemy import event, text
from sqlalchemy.orm import Session

from app.db.database import SessionLocal, engine

BUSY = (409, "command_busy")


def refusal(response) -> tuple[int, str]:
    """Return a coded refusal's status and code."""
    return response.status_code, response.json()["detail"]["code"]


_LOCK_WAITER = text(
    "SELECT EXISTS (SELECT 1 FROM pg_locks JOIN pg_stat_activity USING (pid) "
    "WHERE NOT granted AND datname = current_database())"
)


def wait_for_a_lock_waiter() -> None:
    """Return once any connection to the test database waits on a lock."""
    give_up = monotonic() + 10
    while True:
        with SessionLocal() as probe:
            if probe.execute(_LOCK_WAITER).scalar_one():
                return
        assert monotonic() < give_up, "nothing ever waited on the held lock"
        sleep(0.01)


def before_call(monkeypatch, module, name: str, step: Callable[[], None]) -> None:
    """Run ``step`` inside the command, just before ``module.name`` is called."""
    original = getattr(module, name)

    def wrapped(*args, **kwargs):
        step()
        return original(*args, **kwargs)

    monkeypatch.setattr(module, name, wrapped)


@contextmanager
def _spent_budget(listen: Callable[[Callable[[], None]], Callable[[], None]]) -> Iterator[None]:
    spent = 0.0

    def clock() -> float:
        return monotonic() + spent

    def spend() -> None:
        nonlocal spent
        spent = 3600.0

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("app.db.transaction_budget.monotonic", clock)
        remove = listen(spend)
        try:
            yield
        finally:
            remove()


def budget_spent_at_commit():
    """Run the command budget's clock past its deadline when the command commits."""

    def listen(spend):
        def before_commit(session) -> None:
            if not session.in_nested_transaction():
                spend()

        event.listen(Session, "before_commit", before_commit)
        return lambda: event.remove(Session, "before_commit", before_commit)

    return _spent_budget(listen)


def budget_spent_after(fragment: str):
    """Run the budget's clock past its deadline once a statement containing ``fragment`` ran."""

    def listen(spend):
        def after_cursor_execute(conn, cursor, statement, *args) -> None:
            if fragment in statement:
                spend()

        event.listen(engine, "after_cursor_execute", after_cursor_execute)
        return lambda: event.remove(engine, "after_cursor_execute", after_cursor_execute)

    return _spent_budget(listen)
