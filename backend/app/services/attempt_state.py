"""Decide whether a contained attempt is live and whether it holds a slot.

Response job attempts, response previews and artifact materialization attempts share
these predicates: the SQL forms for queries and fences, the Python forms for a row
already read. Every caller compares them with the database clock.
"""

from datetime import datetime

from sqlalchemy import ColumnElement, and_, func, or_, select
from sqlalchemy.orm import Session

from app.models.domain import (
    ArtifactMaterializationAttempt,
    ResponseJobAttempt,
    ScientificPreviewAttempt,
)

LEASE_EXPIRED = "lease_expired"
DEADLINE_EXCEEDED = "deadline_exceeded"

type AttemptModel = (
    type[ResponseJobAttempt]
    | type[ArtifactMaterializationAttempt]
    | type[ScientificPreviewAttempt]
)
type ContainedAttempt = (
    ResponseJobAttempt | ArtifactMaterializationAttempt | ScientificPreviewAttempt
)


def database_now(db: Session) -> datetime:
    """Read the database wall clock at this instant, after any lock wait so far."""
    return db.execute(select(func.clock_timestamp())).scalar_one()


def _deadline(attempt):
    return attempt.deadline_at if hasattr(attempt, "deadline_at") else attempt.wall_deadline_at


def _lease(attempt):
    return getattr(attempt, "lease_expires_at", None)


def lapse(attempt: ContainedAttempt, moment: datetime) -> str | None:
    """Name the bound that ran out first by ``moment``, or None while the lease and deadline hold.

    A lease that ran out strictly before the deadline is ``lease_expired`` even when the
    deadline has passed since; a tie is ``deadline_exceeded``. A preview has no lease.
    """
    deadline, lease = _deadline(attempt), _lease(attempt)
    if lease is not None and lease <= moment and lease < deadline:
        return LEASE_EXPIRED
    if deadline <= moment:
        return DEADLINE_EXCEEDED
    return None


def within_bounds(model: AttemptModel, moment) -> ColumnElement[bool]:
    """Match an attempt whose deadline, and lease if it has one, are both after ``moment``."""
    bounds = [_deadline(model) > moment]
    lease = _lease(model)
    if lease is not None:
        bounds.append(lease > moment)
    return and_(*bounds)


def live(model: AttemptModel) -> ColumnElement[bool]:
    """Match an unfinished, uncancelled attempt inside its bounds at database wall time."""
    # clock_timestamp(), not now(): the transaction may have waited on locks since it
    # began, and the original deadlines are compared against the wall clock at this instant.
    return and_(
        model.finished_at.is_(None),
        model.cancel_requested_at.is_(None),
        within_bounds(model, func.clock_timestamp()),
    )


def awaiting_release(model: AttemptModel) -> ColumnElement[bool]:
    """Match a claimed attempt whose release has not yet been recorded."""
    return and_(model.released_at.is_(None), model.claimed_at.is_not(None))


def occupies_slot(model: AttemptModel) -> ColumnElement[bool]:
    """Match an attempt that holds its slot.

    A response attempt holds one of its workspace's execution slots from claim to release.
    A preview or materialization attempt is charged to its preparation admission, and holds
    that slot past the admission's own expiry only while it recorded a child or a backend:
    those are what release has to prove absent, and a child started before either is
    recorded is never sent GO without that record.
    """
    if model is ResponseJobAttempt:
        return awaiting_release(model)
    return and_(
        awaiting_release(model),
        or_(model.child_pid.is_not(None), model.backend_pid.is_not(None)),
    )
