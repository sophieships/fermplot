"""The shared interactive preparation slot every bounded scientific read takes.

Typed queries, artifact previews and artifact command preparation contend for the same
per-principal and per-workspace allowance, so one caller cannot multiply its allowance
by moving the same work to another route.
"""

from collections.abc import Iterator
from uuid import UUID

from fastapi import Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.authorization import active_workspace, get_authorization_context
from app.kernel.wire import NO_STORE
from app.db.database import engine
from app.schemas.auth import Principal
from app.schemas.scientific_queries import ADMISSION_TTL_SECONDS
from app.services.scientific_admission import (
    AdmissionRefused,
    admit_preparation,
    finish_preparation,
)


class PreparationSlot:
    """One held slot of the shared interactive allowance, and the release that ends it."""

    def __init__(self, token: UUID) -> None:
        self.token = token
        self._held = True

    def release(self) -> None:
        """Give the slot back in its own short transaction, as soon as preparation ends.

        A route releases explicitly the moment its snapshot closes, so the allowance is
        free before any command transaction opens; the dependency's teardown releases a
        slot whose route refused or raised before reaching that point.
        """
        if not self._held:
            return
        self._held = False
        with Session(engine) as control:
            try:
                finish_preparation(control, self.token)
                control.commit()
            except Exception:
                control.rollback()
                raise


def admitted_preparation(
    actor: Principal = Depends(get_authorization_context),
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
    with Session(engine) as control:
        try:
            token = admit_preparation(
                control,
                workspace_id=active_workspace(actor).id,
                principal_id=actor.id,
                ttl_seconds=ADMISSION_TTL_SECONDS,
            ).token
            control.commit()
        except AdmissionRefused as exc:
            control.rollback()
            raise HTTPException(429, detail=exc.detail, headers=NO_STORE) from exc
        except Exception:
            control.rollback()
            raise
    slot = PreparationSlot(token)
    try:
        yield slot
    finally:
        slot.release()


def demo_preparation(
    actor: Principal = Depends(get_authorization_context),
) -> Iterator[PreparationSlot | None]:
    """Hold a shared preparation slot for the demo account on a heavy synchronous read.

    Every demo visitor is the same principal, so the slot's per-principal allowance is one
    ceiling across all of them, on top of each visitor's per-address rate budget. Other
    callers take no slot here, so their comparisons and exports are unchanged.

    Raises:
        HTTPException: 429 when the demo principal or its workspace allowance is exhausted.
    """
    if not actor.demo:
        yield None
        return
    yield from admitted_preparation(actor)
