"""The elapsed hours a timestamped process-phase bound or sample stores on its run's origin."""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.elapsed import elapsed_hours
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import Run

# Supplied hours are typed or exported to a few decimals, so they are held to 3.6 s
# rather than to the 1e-9 h a rebase moves a point by.
SUPPLIED_HOURS_TOLERANCE = 1e-3
ELAPSED_HOURS_DISAGREE = "elapsed_hours_disagree"


class ElapsedHoursDisagree(Refusal):
    """Supplied elapsed hours are not the hours the row's timestamp has on the run origin."""

    def __init__(self, field: str, supplied: float, derived: float) -> None:
        message = (
            f"{field} {supplied!r} disagrees with {derived!r} h, "
            "the hours of its timestamp after the run origin"
        )
        super().__init__(
            RefusalKind.INVALID,
            ELAPSED_HOURS_DISAGREE,
            text=message,
            message=message,
            field=field,
            supplied_hours=supplied,
            derived_hours=derived,
        )
        self.supplied_hours = supplied
        self.derived_hours = derived


def hours_on_origin(
    field: str, timestamp: datetime, origin: datetime, supplied_hours: float | None
) -> float:
    """Return the hours ``timestamp`` lies after ``origin``.

    A naive ``timestamp`` is read as UTC.

    Raises:
        ElapsedHoursDisagree: ``supplied_hours`` are more than 1e-3 h from them.
    """
    instant = timestamp if timestamp.tzinfo is not None else timestamp.replace(tzinfo=UTC)
    derived = elapsed_hours(instant, origin)
    # Rounded to 1e-9 h so float error cannot refuse hours exactly at the tolerance
    # (4.001 - 4.0 is 0.0010000000000003).
    if (
        supplied_hours is not None
        and round(abs(supplied_hours - derived), 9) > SUPPLIED_HOURS_TOLERANCE
    ):
        raise ElapsedHoursDisagree(field, supplied_hours, derived)
    return derived


def elapsed_hours_on_origin(
    session: Session,
    run_id: UUID | str,
    field: str,
    timestamp: datetime | None,
    supplied_hours: float | None,
    *,
    keep_supplied: bool = False,
) -> float | None:
    """Return the elapsed hours a process-phase bound or a sample stores.

    On a run with an origin, a row with a timestamp stores the hours of that timestamp,
    and supplied hours more than 1e-3 h from them are refused. ``keep_supplied`` keeps
    supplied hours and derives only absent ones, as ingestion does. The origin is read
    under the run row lock, so a rebase cannot move it before the caller writes.

    Raises:
        ElapsedHoursDisagree: The supplied hours disagree with the timestamp.
    """
    if timestamp is None or (keep_supplied and supplied_hours is not None):
        return supplied_hours
    origin = session.execute(
        select(Run.origin_ts_utc).where(Run.id == run_id).with_for_update()
    ).scalar_one()
    if origin is None:
        return supplied_hours
    return hours_on_origin(field, timestamp, origin, supplied_hours)
