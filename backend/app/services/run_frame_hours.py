"""The elapsed hours a timestamped process-phase bound or sample stores on its run's origin."""

from datetime import UTC, datetime

from app.core.elapsed import elapsed_hours, project_instant
from app.kernel.refusals import Refusal, RefusalKind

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


def sample_run_hours(
    hours: float | None, instant: datetime | None, origin: datetime | None
) -> float | None:
    """Return the stored sample hours or place its instant on the run origin."""
    if hours is None and instant is not None and origin is not None:
        return elapsed_hours(instant, origin)
    return hours


def sample_instant(
    hours: float | None, instant: datetime | None, origin: datetime | None
) -> datetime | None:
    """Return the stored collection instant or place sample hours on the run origin."""
    if instant is None and hours is not None and origin is not None:
        try:
            return project_instant(hours, origin)
        except OverflowError:
            return None
    return instant


def hours_on_origin(
    field: str,
    timestamp: datetime | None,
    origin: datetime | None,
    supplied_hours: float | None,
    *,
    check_supplied: bool = True,
) -> float | None:
    """Return the elapsed hours a process-phase bound or a sample stores.

    A row with a timestamp on a run with an origin stores the hours of that timestamp;
    any other row stores its supplied hours. A naive ``timestamp`` is read as UTC.
    ``origin`` is the run's, read under the run row lock, so a rebase cannot move it
    before the caller writes. Ingestion passes ``check_supplied`` only for a declared
    origin: a file's hours cannot be held to an origin derived from whichever file
    arrived first.

    Raises:
        ElapsedHoursDisagree: ``check_supplied`` and the supplied hours are more than
            1e-3 h from the timestamp's.
    """
    if timestamp is None or origin is None:
        return supplied_hours
    instant = timestamp if timestamp.tzinfo is not None else timestamp.replace(tzinfo=UTC)
    derived = elapsed_hours(instant, origin)
    # Rounded to 1e-9 h so float error cannot refuse hours exactly at the tolerance
    # (4.001 - 4.0 is 0.0010000000000003).
    if (
        check_supplied
        and supplied_hours is not None
        and round(abs(supplied_hours - derived), 9) > SUPPLIED_HOURS_TOLERANCE
    ):
        raise ElapsedHoursDisagree(field, supplied_hours, derived)
    return derived
