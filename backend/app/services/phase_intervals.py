"""Position and validate process phase bounds in the run's time frame."""

from collections.abc import Collection
from datetime import datetime
from typing import TypedDict
from uuid import UUID

from app.kernel.refusals import Refusal, RefusalKind
from app.services.run_frame_hours import hours_on_origin

INVALID_PROCESS_PHASE = "invalid_process_phase"


class PhaseInterval(TypedDict):
    start_event_id: UUID | None
    start_ts_utc: datetime | None
    end_ts_utc: datetime | None
    start_time_hours: float | None
    end_time_hours: float | None


class InvalidProcessPhase(Refusal):
    """A process phase names an event of another run or an interval it cannot have."""

    def __init__(self, message: str) -> None:
        super().__init__(RefusalKind.INVALID, INVALID_PROCESS_PHASE, message=message)


def _validate_phase_interval(
    *,
    start_event_id: UUID | None,
    start_ts_utc: datetime | None,
    end_ts_utc: datetime | None,
    start_time_hours: float | None,
    end_time_hours: float | None,
) -> None:
    if start_event_id is None and start_ts_utc is None and start_time_hours is None:
        raise InvalidProcessPhase(
            "process phase requires start_event_id, start_ts_utc, or start_time_hours"
        )
    if start_ts_utc is not None and end_ts_utc is not None and end_ts_utc < start_ts_utc:
        raise InvalidProcessPhase("end_ts_utc must be greater than or equal to start_ts_utc")
    if (
        start_time_hours is not None
        and end_time_hours is not None
        and end_time_hours < start_time_hours
    ):
        raise InvalidProcessPhase(
            "end_time_hours must be greater than or equal to start_time_hours"
        )


def place_phase_interval(
    origin: datetime | None, interval: PhaseInterval, sent: Collection[str]
) -> None:
    """Place each bound the request sent on the run origin, then check the interval.

    A sent bound with a timestamp on a run with an origin takes the hours of that
    timestamp; every other bound keeps the hours the interval holds.

    Raises:
        ElapsedHoursDisagree: A sent bound's hours disagree with its timestamp.
        InvalidProcessPhase: The placed interval has no start or runs backwards.
    """
    for ts_field, hours_field in (
        ("start_ts_utc", "start_time_hours"),
        ("end_ts_utc", "end_time_hours"),
    ):
        if ts_field not in sent and hours_field not in sent:
            continue
        supplied = interval[hours_field] if hours_field in sent else None
        derived = hours_on_origin(hours_field, interval[ts_field], origin, supplied)
        if derived is not None:
            interval[hours_field] = derived
    _validate_phase_interval(**interval)
