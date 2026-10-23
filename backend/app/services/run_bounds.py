"""Parse run discovery time bounds."""

from datetime import datetime, timedelta, timezone

from app.kernel.refusals import Refusal, RefusalKind


class InvalidRunFilter(Refusal):
    """A run discovery filter value was refused; the message is the caller-facing detail."""

    def __init__(self, message: str) -> None:
        super().__init__(RefusalKind.INVALID, text=message)


def parse_started_bound(
    value: str | None,
    field: str,
    *,
    end_of_day: bool = False,
) -> datetime | None:
    """Parse a `started_*` bound as UTC, treating a date-only value as a whole day.

    `run_start_ts_utc` is timestamptz, so a naive bound would be read in the session's
    zone. A date-only upper bound advances to the following midnight (applied exclusively).
    """
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise InvalidRunFilter(f"{field} must be an ISO 8601 date or datetime") from exc
    date_only = len(value.strip()) == 10
    if date_only and end_of_day:
        parsed += timedelta(days=1)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
