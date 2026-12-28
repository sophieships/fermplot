"""Shared admission for interactive scientific preparation.

Typed queries, response previews, artifact preparation and plan revision captures
contend for the same per-principal and per-workspace allowance.
"""

from collections.abc import Generator, Iterator
from contextlib import contextmanager
from uuid import UUID

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.auth import active_workspace, get_authorization_context
from app.core.access_log import route_template
from app.db import database
from app.db.database import engine, get_db
from app.kernel.wire import NO_STORE
from app.schemas.auth import Principal
from app.schemas.scientific_queries import ADMISSION_TTL_SECONDS
from app.services.command_transactions import execute_bounded_command
from app.services.scientific_admission import (
    AdmissionRefused,
    admit_preparation,
    finish_preparation,
)


def get_scientific_db(request: Request, db: Session = Depends(get_db)) -> Iterator[Session]:
    """Release the authorization transaction before acquiring the read-only snapshot."""
    bind = db.get_bind()
    db.close()
    operation = route_template(request.scope)
    with database.scientific_read_session(bind, operation=operation) as snapshot:
        yield snapshot


class PreparationSlot:
    """Admission to the shared interactive preparation allowance."""

    def __init__(self, actor: Principal) -> None:
        self._actor = actor
        self._token: UUID | None = None

    def acquire(self) -> None:
        """Take a slot in its own short transaction when preparation needs one."""
        if self._token is not None:
            return
        with Session(engine) as control:
            try:
                self._token = execute_bounded_command(
                    control,
                    lambda _: (
                        admit_preparation(
                            control,
                            workspace_id=active_workspace(self._actor).id,
                            principal_id=self._actor.id,
                            demo_session_id=self._actor.session_id if self._actor.demo else None,
                            ttl_seconds=ADMISSION_TTL_SECONDS,
                        ).token
                    ),
                )
            except AdmissionRefused as exc:
                raise HTTPException(429, detail=exc.detail, headers=NO_STORE) from exc

    def release(self) -> None:
        """Give the slot back in its own short transaction, as soon as preparation ends.

        A route can release explicitly before its command transaction opens. The
        dependency also releases the slot on teardown if the route raises first.
        """
        if self._token is None:
            return
        token, self._token = self._token, None
        with Session(engine) as control:
            try:
                finish_preparation(control, token)
                control.commit()
            except Exception:
                control.rollback()
                raise


@contextmanager
def _preparation_slot(actor: Principal) -> Generator[PreparationSlot]:
    slot = PreparationSlot(actor)
    try:
        yield slot
    finally:
        slot.release()


def deferred_preparation_slot(
    actor: Principal = Depends(get_authorization_context),
) -> Iterator[PreparationSlot]:
    """Provide a slot the caller can acquire on demand."""
    with _preparation_slot(actor) as slot:
        yield slot


def admitted_preparation(
    actor: Principal = Depends(get_authorization_context),
    db: Session = Depends(get_db),
) -> Iterator[PreparationSlot]:
    """Hold one shared interactive preparation slot on a session of its own.

    The admission is taken and given back on short control transactions that belong to
    nothing else: not the route's request session, not the read-only scientific snapshot,
    and not the command transaction. No admission lock is held while the request reads,
    and no command waits on one. The route that declares this dependency also declares
    its own role, which is the only permission the route contract carries.

    Raises:
        HTTPException: 429 when the principal or workspace allowance is exhausted.
    """
    db.close()
    with _preparation_slot(actor) as slot:
        slot.acquire()
        yield slot


def demo_preparation(
    actor: Principal = Depends(get_authorization_context),
    db: Session = Depends(get_db),
) -> Iterator[PreparationSlot | None]:
    """Hold a shared preparation slot for the demo account on a heavy synchronous read.

    Each demo session has its own concurrency limit. Visitors share the account's
    minute limit and the workspace limits. Other callers take no slot here.

    Raises:
        HTTPException: 429 when the demo principal or its workspace allowance is exhausted.
    """
    if not actor.demo:
        yield None
        return
    yield from admitted_preparation(actor, db)
