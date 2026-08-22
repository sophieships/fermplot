"""Rate limiting configuration using slowapi."""

import os
import re

from fastapi import Request
from slowapi import Limiter
from slowapi.util import get_remote_address


def _validate_rate_limit(value: str) -> None:
    """Validate rate limit string format (e.g., '60/minute', '5/second')."""
    if not re.match(r"^\d+/(second|minute|hour|day)$", value):
        raise ValueError(
            f"Invalid rate limit format: {value!r}. "
            "Expected format: <number>/(second|minute|hour|day) "
            "e.g., '60/minute', '5/second'"
        )


def _get_client_ip(request: Request) -> str:
    """Extract client IP, checking X-Forwarded-For for proxy setups.

    Uses the FIRST IP in X-Forwarded-For (the original client),
    not the last (which would be the most recent proxy).
    """
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        # Get the first IP (original client), strip whitespace
        first_ip = forwarded.split(",")[0].strip()
        if first_ip:
            return first_ip
    return get_remote_address(request)


limiter = Limiter(key_func=_get_client_ip)

# Rate limit configurations (validated at startup)
UPLOAD_LIMIT = os.getenv("RATE_LIMIT_UPLOAD", "5/minute")
DATA_LIMIT = os.getenv("RATE_LIMIT_DATA", "100/minute")
WRITE_LIMIT = os.getenv("RATE_LIMIT_WRITE", "30/minute")
AUTH_LIMIT = os.getenv("RATE_LIMIT_AUTH", "60/minute")
# Sign-in is the one auth route where every request is a password guess, so it
# gets its own budget instead of sharing the identity-introspection one.
LOGIN_LIMIT = os.getenv("RATE_LIMIT_LOGIN", "10/minute")
QUERY_LIMIT = os.getenv("RATE_LIMIT_QUERY", "20/minute")
VERIFY_LIMIT = os.getenv("RATE_LIMIT_VERIFY", "2/minute")

# Validate all rate limit constants at module load time
for name, value in [
    ("RATE_LIMIT_UPLOAD", UPLOAD_LIMIT),
    ("RATE_LIMIT_DATA", DATA_LIMIT),
    ("RATE_LIMIT_WRITE", WRITE_LIMIT),
    ("RATE_LIMIT_AUTH", AUTH_LIMIT),
    ("RATE_LIMIT_LOGIN", LOGIN_LIMIT),
    ("RATE_LIMIT_QUERY", QUERY_LIMIT),
    ("RATE_LIMIT_VERIFY", VERIFY_LIMIT),
]:
    try:
        _validate_rate_limit(value)
    except ValueError as e:
        raise ValueError(f"Invalid {name}={value!r}: {e}") from e
