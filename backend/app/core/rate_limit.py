"""Rate limiting configuration using slowapi."""

import os

from fastapi import Request
from slowapi import Limiter
from slowapi.util import get_remote_address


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

# Rate limit configurations
UPLOAD_LIMIT = os.getenv("RATE_LIMIT_UPLOAD", "5/minute")
DATA_LIMIT = os.getenv("RATE_LIMIT_DATA", "100/minute")
WRITE_LIMIT = os.getenv("RATE_LIMIT_WRITE", "30/minute")
AUTH_LIMIT = os.getenv("RATE_LIMIT_AUTH", "60/minute")
QUERY_LIMIT = os.getenv("RATE_LIMIT_QUERY", "20/minute")
