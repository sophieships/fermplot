"""Parse run discovery time bounds."""

from datetime import datetime, timedelta, timezone
from fastapi import HTTPException


def _parse_started_bound(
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
        raise HTTPException(
            status_code=422,
            detail=f"{field} must be an ISO 8601 date or datetime",
        ) from exc
    date_only = len(value.strip()) == 10
    if date_only and end_of_day:
        parsed += timedelta(days=1)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
