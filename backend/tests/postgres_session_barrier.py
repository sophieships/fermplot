"""Deterministic PostgreSQL session stepping for integration race tests."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from types import TracebackType
from typing import Self, TypeVar

from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

StepResult = TypeVar("StepResult")


@dataclass(frozen=True)
class SessionStep:
    """One named operation assigned to a persistent database session."""

    session: str
    label: str


class PostgresSessionBarrier:
    """Run a declared step order across N independent PostgreSQL sessions.

    Entering the context opens and checks out one distinct connection for every
    name in ``session_names``. ``step`` runs an operation only when its session
    and label match the next declared ``SessionStep``; ``assert_step`` also
    asserts the state visible to that session before a later step may run. All
    sessions remain open across steps, so transaction snapshots and commits can
    be interleaved deterministically. Exiting rolls back unfinished work and
    closes every session.
    """

    def __init__(
        self,
        engine: Engine,
        *,
        session_names: Sequence[str],
        steps: Sequence[SessionStep],
    ) -> None:
        if engine.dialect.name != "postgresql":
            raise ValueError("PostgresSessionBarrier requires a PostgreSQL engine")
        if len(session_names) < 2:
            raise ValueError("PostgresSessionBarrier requires at least two sessions")
        if any(not name.strip() for name in session_names):
            raise ValueError("session names must not be blank")
        if len(set(session_names)) != len(session_names):
            raise ValueError("session names must be unique")

        known_sessions = frozenset(session_names)
        unknown_steps = [step.session for step in steps if step.session not in known_sessions]
        if unknown_steps:
            raise ValueError(f"steps reference unknown sessions: {unknown_steps}")
        if any(not step.label.strip() for step in steps):
            raise ValueError("step labels must not be blank")

        self._engine = engine
        self._session_names = tuple(session_names)
        self._steps = tuple(steps)
        self._sessions: dict[str, Session] = {}
        self._next_step = 0

    def __enter__(self) -> Self:
        if self._sessions:
            raise RuntimeError("PostgresSessionBarrier cannot be entered twice")

        backend_pids: set[int] = set()
        try:
            for name in self._session_names:
                session = Session(self._engine, autoflush=False)
                self._sessions[name] = session
                backend_pid = session.scalar(text("SELECT pg_backend_pid()"))
                if not isinstance(backend_pid, int):
                    raise RuntimeError("PostgreSQL did not return a backend PID")
                backend_pids.add(backend_pid)
        except BaseException:
            self._close_sessions()
            raise

        if len(backend_pids) != len(self._session_names):
            self._close_sessions()
            raise RuntimeError("barrier sessions did not receive independent connections")
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        try:
            if exc_type is None and self._next_step != len(self._steps):
                pending = self._steps[self._next_step :]
                raise AssertionError(f"barrier exited with pending steps: {pending}")
        finally:
            self._close_sessions()

    def session(self, name: str) -> Session:
        """Return one entered persistent session for code exercised by a step."""
        try:
            return self._sessions[name]
        except KeyError as exc:
            if name not in self._session_names:
                raise ValueError(f"unknown barrier session: {name}") from exc
            raise RuntimeError("PostgresSessionBarrier must be entered first") from exc

    def step(
        self,
        session_name: str,
        label: str,
        operation: Callable[[Session], StepResult],
    ) -> StepResult:
        """Run the next declared operation on its persistent session."""
        if self._next_step >= len(self._steps):
            raise AssertionError(f"unexpected step after plan completed: {session_name}.{label}")

        actual = SessionStep(session=session_name, label=label)
        expected = self._steps[self._next_step]
        if actual != expected:
            raise AssertionError(f"expected barrier step {expected}, received {actual}")

        result = operation(self.session(session_name))
        self._next_step += 1
        return result

    def assert_step(
        self,
        session_name: str,
        label: str,
        operation: Callable[[Session], StepResult],
        *,
        expected: StepResult,
    ) -> StepResult:
        """Run one step and assert the exact state visible at that checkpoint."""
        observed = self.step(session_name, label, operation)
        assert observed == expected, (
            f"barrier step {session_name}.{label} saw {observed!r}; expected {expected!r}"
        )
        return observed

    def _close_sessions(self) -> None:
        for session in self._sessions.values():
            session.rollback()
            session.close()
        self._sessions.clear()
