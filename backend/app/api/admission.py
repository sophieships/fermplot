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
from app.db.database import get_db
from app.schemas.auth import Principal
from app.schemas.scientific_queries import ADMISSION_TTL_SECONDS
from app.services.scientific_admission import (
    AdmissionRefused,
    admit_preparation,
    finish_preparation,
)

NO_STORE = {"Cache-Control": "private, no-store"}


def admitted_preparation(
    actor: Principal = Depends(get_authorization_context),
    control: Session = Depends(get_db),
) -> Iterator[UUID]:
    """Hold one shared interactive preparation slot for the length of this request.

    The control transaction commits before any scientific snapshot opens, so no
    admission lock is held while the request reads, and the slot is released in a second
    short transaction whether the request succeeded, refused or raised. The route that
    declares this dependency also declares its own role, which is the only permission the
    route contract carries.

    Raises:
        HTTPException: 429 when the principal or workspace allowance is exhausted.
    """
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
    try:
        yield token
    finally:
        try:
            finish_preparation(control, token)
            control.commit()
        except Exception:
            control.rollback()
            raise
