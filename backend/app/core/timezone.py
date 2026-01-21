"""Timezone validation helpers."""

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def validate_iana_timezone(value: str) -> None:
    """Validate an IANA timezone identifier."""
    try:
        ZoneInfo(value)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(
            f"Invalid timezone '{value}'. Expected an IANA timezone name."
        ) from exc
