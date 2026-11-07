"""Revocations, races and budget clocks for routes on the platform command executor."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from threading import Thread
from time import monotonic, sleep
from uuid import uuid4

import pytest
from fastapi import Depends
from sqlalchemy import delete, event, text, update
from sqlalchemy.orm import Session

from app.core.auth import require_auth
from app.core.authorization import require_platform_admin
from app.db.database import SessionLocal, engine
from app.models.domain import ServicePrincipal, ServicePrincipalRole, User, UserRole, UserSession
from app.schemas.auth import Principal
from tests.factories.users import lapse_family

BUSY = (409, "command_busy")
REVOKED = (401, "credential_revoked")
ADMIN_REQUIRED = (403, "platform_admin_required")


def revocation(kind: str, actor: Principal):
    """Return the statement that takes ``kind`` of platform authority from ``actor``."""
    human = actor.principal_type == "user"
    identity, grant = (User, UserRole) if human else (ServicePrincipal, ServicePrincipalRole)
    grant_owner = UserRole.user_id if human else ServicePrincipalRole.service_principal_id
    return {
        "deactivated": update(identity).where(identity.id == actor.id).values(is_active=False),
        "session_revoked": update(UserSession)
        .where(UserSession.id == actor.session_id)
        .values(revoked_at=datetime.now(timezone.utc), revoked_reason="logout"),
        "grant_removed": delete(grant).where(grant_owner == actor.id),
        "key_rotated": update(ServicePrincipal)
        .where(ServicePrincipal.id == actor.id)
        .values(api_key_hash=uuid4().hex * 2),
    }[kind]


def revoke(kind: str, actor: Principal) -> None:
    """Commit the revocation in its own session."""
    with SessionLocal() as db:
        db.execute(revocation(kind, actor))
        db.commit()


def admit_then_revoke(kind: str) -> Callable[..., Principal]:
    """Replace the admission gate with one that admits, then revokes before the command runs."""

    def dependency(actor: Principal = Depends(require_auth)) -> Principal:
        require_platform_admin(actor)
        revoke(kind, actor)
        return actor

    return dependency


def refusal(response) -> tuple[int, str]:
    """Return a coded refusal's status and code."""
    return response.status_code, response.json()["detail"]["code"]


def _waiting(pid: int) -> bool:
    with SessionLocal() as probe:
        return probe.execute(
            text("SELECT EXISTS (SELECT 1 FROM pg_locks WHERE pid = :pid AND NOT granted)"),
            {"pid": pid},
        ).scalar_one()


class Race:
    """Run a statement from a second connection and wait until it blocks on a lock."""

    def __init__(self, statement, observe: Callable[[Session], object]) -> None:
        self.statement = statement
        self.observe = observe
        self.observed: object = None
        self._pid: int | None = None
        self._thread = Thread(target=self._run)

    def _run(self) -> None:
        with SessionLocal() as db:
            self._pid = db.execute(text("SELECT pg_backend_pid()")).scalar_one()
            db.execute(self.statement)
            self.observed = self.observe(db)
            db.commit()

    def start_and_wait_blocked(self) -> None:
        """Start the statement and return once it waits on a lock the command holds."""
        self._thread.start()
        give_up = monotonic() + 10
        while self._pid is None or not _waiting(self._pid):
            assert self._thread.is_alive(), "the revocation finished without waiting"
            assert monotonic() < give_up, "the revocation never waited on the command"
            sleep(0.01)

    def join(self) -> None:
        """Wait for the statement to commit."""
        self._thread.join(timeout=10)
        assert not self._thread.is_alive()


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


def expiring_in_command(
    monkeypatch, module, actor: Principal, *, name: str = "log_event"
) -> Principal:
    """Return ``actor``, whose session family lapses inside the command before ``module.name``.

    The lapse is written in the command's own transaction: another connection would wait on
    the family row the command share-locks until it commits.
    """
    original = getattr(module, name)

    def wrapped(db, *args, **kwargs):
        lapse_family(db, actor.session_id)
        return original(db, *args, **kwargs)

    monkeypatch.setattr(module, name, wrapped)
    return actor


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
