"""Read the timezone-aware UTC wall clock for service and worker timestamps."""

from datetime import datetime, timezone


def utc_now() -> datetime:
    """Return the current wall-clock time in UTC."""
    return datetime.now(timezone.utc)
