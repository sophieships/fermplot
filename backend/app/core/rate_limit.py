"""Rate limiting configuration using slowapi."""

import os

from fastapi import Request
from slowapi import Limiter
from slowapi.util import get_remote_address


def _get_client_ip(request: Request) -> str:
    """Extract client IP, checking X-Forwarded-For for proxy setups."""
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        return forwarded.split(",")[-1].strip()
    return get_remote_address(request)


limiter = Limiter(key_func=_get_client_ip)

# Rate limit configurations
UPLOAD_LIMIT = os.getenv("RATE_LIMIT_UPLOAD", "5/minute")
DATA_LIMIT = os.getenv("RATE_LIMIT_DATA", "100/minute")
WRITE_LIMIT = os.getenv("RATE_LIMIT_WRITE", "30/minute")
