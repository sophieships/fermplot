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
    """Return the peer address to charge a request to, behind a proxy or not.

    Every value here is a request header, so the only question that matters is
    which one the deployment's own proxy overwrites. Both nginx hops set
    ``X-Real-IP $remote_addr``, which *replaces* anything the client sent, so it
    is preferred. Production runs two of them: the host vhost
    (``docker/nginx/app-vhost.example.conf``) resolves ``$remote_addr`` to the
    address Cloudflare vouched for, and the compose nginx
    (``docker/nginx/nginx.conf.template``) trusts that hop's ``X-Real-IP``
    through ``set_real_ip_from`` rather than overwriting it with the docker
    gateway address, which would charge every visitor to one bucket.

    ``X-Forwarded-For`` is the fallback, and the LAST entry is the one to use —
    not the first. nginx forwards it as ``$proxy_add_x_forwarded_for``, which
    appends the real peer to whatever the client supplied, so the first entry is
    attacker-chosen. Keying on it let a single host rotate the header and buy
    itself an unbounded password-guessing budget against ``/api/auth/login``.
    With more than one proxy in front, the last entry over-aggregates onto the
    nearest hop, which throttles too much rather than too little.
    """
    real_ip = request.headers.get("X-Real-IP")
    if real_ip and real_ip.strip():
        return real_ip.strip()
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        nearest_hop = forwarded.split(",")[-1].strip()
        if nearest_hop:
            return nearest_hop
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
# The public sign-up form: every request writes a row and mails an
# administrator, so one host gets a small budget rather than the data one.
ACCESS_REQUEST_LIMIT = os.getenv("RATE_LIMIT_ACCESS_REQUEST", "5/minute")
# The public forgot-password form: every request may send a mail, and a host
# that can ask freely can flood one inbox, so it gets the sign-up form's budget.
PASSWORD_RESET_LIMIT = os.getenv("RATE_LIMIT_PASSWORD_RESET", "5/minute")
QUERY_LIMIT = os.getenv("RATE_LIMIT_QUERY", "20/minute")
VERIFY_LIMIT = os.getenv("RATE_LIMIT_VERIFY", "2/minute")

# Validate all rate limit constants at module load time
for name, value in [
    ("RATE_LIMIT_UPLOAD", UPLOAD_LIMIT),
    ("RATE_LIMIT_DATA", DATA_LIMIT),
    ("RATE_LIMIT_WRITE", WRITE_LIMIT),
    ("RATE_LIMIT_AUTH", AUTH_LIMIT),
    ("RATE_LIMIT_LOGIN", LOGIN_LIMIT),
    ("RATE_LIMIT_ACCESS_REQUEST", ACCESS_REQUEST_LIMIT),
    ("RATE_LIMIT_PASSWORD_RESET", PASSWORD_RESET_LIMIT),
    ("RATE_LIMIT_QUERY", QUERY_LIMIT),
    ("RATE_LIMIT_VERIFY", VERIFY_LIMIT),
]:
    try:
        _validate_rate_limit(value)
    except ValueError as e:
        raise ValueError(f"Invalid {name}={value!r}: {e}") from e
