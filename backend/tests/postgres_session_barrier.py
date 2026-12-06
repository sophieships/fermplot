"""Deterministic PostgreSQL session stepping for integration race tests."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from types import TracebackType
from typing import Self, TypeVar

from sqlalchemy import Connection, Engine, text
from sqlalchemy.orm import Session

StepResult = TypeVar("StepResult")


class BarrierStepError(RuntimeError):
    """A step ran out of the declared order, or the plan was left unfinished."""


class BarrierVisibilityError(RuntimeError):
    """An ``assert_step`` checkpoint saw state other than what was declared.

    Not an ``AssertionError``: a race test's ``xfail(raises=AssertionError)`` must be
    satisfied only by its own symptom assertion.
    """


@dataclass(frozen=True)
class SessionStep:
    """One named operation assigned to a persistent database session."""

    session: str
    label: str


STATEMENT_GUARD_SECONDS = 30


class PostgresSessionBarrier:
    """Run a declared step order across N independent PostgreSQL sessions.

    One connection per name is held for the whole context, starting with no transaction
    in progress. Every held connection gets a ``lock_timeout`` of ``timeout_seconds``, so
    a step blocked on a lock fails with ``55P03`` instead of hanging, and a
    ``statement_timeout`` of ``STATEMENT_GUARD_SECONDS`` against any other hang. Harness errors are
    ``RuntimeError`` subclasses so a strict ``xfail(raises=AssertionError)`` cannot be
    satisfied by them.
    """

    def __init__(
        self,
        engine: Engine,
        *,
        session_names: Sequence[str],
        steps: Sequence[SessionStep],
        timeout_seconds: float = 30.0,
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
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")

        self._engine = engine
        self._session_names = tuple(session_names)
        self._steps = tuple(steps)
        self._timeout_ms = int(timeout_seconds * 1000)
        self._connections: dict[str, Connection] = {}
        self._sessions: dict[str, Session] = {}
        self._next_step = 0

    def __enter__(self) -> Self:
        if self._sessions:
            raise RuntimeError("PostgresSessionBarrier cannot be entered twice")

        backend_pids: set[int] = set()
        try:
            for name in self._session_names:
                connection = self._engine.connect()
                self._connections[name] = connection
                connection.execute(text(f"SET lock_timeout = {self._timeout_ms}"))
                connection.execute(
                    text(f"SET statement_timeout = {STATEMENT_GUARD_SECONDS * 1000}")
                )
                connection.commit()
                backend_pid = connection.connection.driver_connection.info.backend_pid
                if not isinstance(backend_pid, int):
                    raise RuntimeError("PostgreSQL did not return a backend PID")
                backend_pids.add(backend_pid)
                self._sessions[name] = Session(bind=connection, autoflush=False)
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
                raise BarrierStepError(f"barrier exited with pending steps: {pending}")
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

    def connection(self, name: str) -> Connection:
        """Return the connection held for ``name`` across the whole context."""
        try:
            return self._connections[name]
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
            raise BarrierStepError(f"unexpected step after plan completed: {session_name}.{label}")

        actual = SessionStep(session=session_name, label=label)
        expected = self._steps[self._next_step]
        if actual != expected:
            raise BarrierStepError(f"expected barrier step {expected}, received {actual}")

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
        if observed != expected:
            raise BarrierVisibilityError(
                f"barrier step {session_name}.{label} saw {observed!r}; expected {expected!r}"
            )
        return observed

    def _close_sessions(self) -> None:
        """Roll back and close every session and connection, tolerating failures."""
        errors: list[BaseException] = []
        for session in self._sessions.values():
            for action in (session.rollback, session.close):
                try:
                    action()
                except Exception as exc:  # noqa: BLE001 - collect, keep closing
                    errors.append(exc)
        self._sessions.clear()
        for connection in self._connections.values():
            try:
                connection.close()
            except Exception as exc:  # noqa: BLE001 - collect, keep closing
                errors.append(exc)
        self._connections.clear()
        if errors:
            raise ExceptionGroup("barrier cleanup failed", errors)
