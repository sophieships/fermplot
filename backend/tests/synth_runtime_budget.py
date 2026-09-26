"""The wall-clock budget one default synthetic organism run must stay inside."""

from collections.abc import Iterator
from contextlib import contextmanager
from time import perf_counter

BUDGET_SECONDS = 5.0


@contextmanager
def within_runtime_budget() -> Iterator[None]:
    """Fail the enclosed simulation when it runs longer than the shared budget."""
    started = perf_counter()
    yield
    assert perf_counter() - started < BUDGET_SECONDS
