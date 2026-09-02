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

    This is deliberately not an ``AssertionError``: a race test marks its one
    symptom assertion ``xfail(raises=AssertionError)``, and harness checkpoints
    must never satisfy that marker in its place.
    """


@dataclass(frozen=True)
class SessionStep:
    """One named operation assigned to a persistent database session."""

    session: str
    label: str


class PostgresSessionBarrier:
    """Run a declared step order across N independent PostgreSQL sessions.

    Entering the context checks out one distinct connection per name in
    ``session_names`` and holds it for the whole context, so a session keeps the
    same backend across commits and its transaction snapshot survives between
    steps. Every session starts with no transaction in progress, exactly like a
    request-scoped ``get_db`` session, so code under test may still choose its
    isolation level (``barrier.connection(name).execution_options(
    isolation_level="REPEATABLE READ")`` before that session's first statement).

    The barrier is single-threaded: the test drives every step from one thread,
    usually by injecting ``step`` calls into the code under test (monkeypatch a
    loader to run the writer's step mid-request). ``step`` runs an operation
    only when its session and label match the next declared ``SessionStep``;
    ``assert_step`` also asserts the state visible to that session before a
    later step may run. Nothing prevents one session's statement from blocking
    on a lock another barrier session holds, so every held connection gets
    ``lock_timeout`` and ``statement_timeout`` of ``timeout_seconds`` and a
    blocked step fails instead of hanging the test run. Exiting rolls back
    unfinished work and closes every session and connection.

    Harness misuse (a step out of order, a plan left unfinished) raises
    ``BarrierStepError`` and a failed checkpoint raises ``BarrierVisibilityError``,
    both ``RuntimeError`` subclasses, so a test's strict
    ``xfail(raises=AssertionError)`` can only be satisfied by the test's own
    symptom assertion.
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
                connection.execute(text(f"SET statement_timeout = {self._timeout_ms}"))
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
        """Roll back and close every session and connection, tolerating failures.

        One session whose rollback raises (its backend was terminated, say) must
        not leave the remaining connections checked out for the next test.
        """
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
