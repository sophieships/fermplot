"""Decide whether a response preview is live and whether it holds its slot.

The SQL forms serve queries and fences, the Python form a row already read. Every caller
compares them with the database clock.
"""

from datetime import datetime

from sqlalchemy import ColumnElement, and_

from app.core.clock import clock_time
from app.models.domain import ScientificPreviewAttempt

DEADLINE_EXCEEDED = "deadline_exceeded"

type AttemptModel = type[ScientificPreviewAttempt]
type ContainedAttempt = ScientificPreviewAttempt


def lapse(attempt: ContainedAttempt, moment: datetime) -> str | None:
    """Return ``deadline_exceeded`` once the deadline is not after ``moment``, else None."""
    return DEADLINE_EXCEEDED if attempt.deadline_at <= moment else None


def within_bounds(model: AttemptModel, moment) -> ColumnElement[bool]:
    """Match a preview whose deadline is after ``moment``."""
    return model.deadline_at > moment


def live(model: AttemptModel) -> ColumnElement[bool]:
    """Match an unfinished, uncancelled preview inside its deadline at database wall time."""
    # clock_timestamp(), not now(): the transaction may have waited on locks since it
    # began, and the original deadline is compared against the wall clock at this instant.
    return and_(
        model.finished_at.is_(None),
        model.cancel_requested_at.is_(None),
        within_bounds(model, clock_time()),
    )


def awaiting_release(model: AttemptModel) -> ColumnElement[bool]:
    """Match a claimed preview whose release has not yet been recorded."""
    return and_(model.released_at.is_(None), model.claimed_at.is_not(None))


def occupies_slot(model: AttemptModel) -> ColumnElement[bool]:
    """Match a preview that holds its slot past its admission's own expiry.

    A preview is charged to its preparation admission, and keeps that slot after the
    admission expires only while it has a registered backend, which release has to prove
    absent.
    """
    return and_(awaiting_release(model), model.backend_pid.is_not(None))
