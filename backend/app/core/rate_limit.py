"""Rate limiting configuration using slowapi."""

import ipaddress
import os
import re
from uuid import UUID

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

    ``X-Real-IP`` is preferred: both nginx hops set it from ``$remote_addr``, replacing
    anything the client sent. ``X-Forwarded-For`` is the fallback and its LAST entry is
    used: nginx appends the real peer, so the first entry is attacker-chosen, and keying
    on it gave one host an unbounded password-guessing budget against ``/api/auth/login``.
    """
    real_ip = request.headers.get("X-Real-IP")
    if real_ip is not None and real_ip.strip():
        return real_ip.strip()
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded is not None:
        nearest_hop = forwarded.split(",")[-1].strip()
        if nearest_hop:
            return nearest_hop
    return get_remote_address(request)


def client_rate_key(request: Request) -> str:
    """Return the address a per-client budget is keyed by.

    An IPv6 client is keyed by its /64: one subscriber is routinely handed a whole /64,
    so keying by the full address gave it an unbounded number of budgets.
    """
    address = _get_client_ip(request)
    try:
        parsed = ipaddress.ip_address(address)
    except ValueError:
        return address
    if not isinstance(parsed, ipaddress.IPv6Address):
        return address
    if parsed.ipv4_mapped is not None:
        return str(parsed.ipv4_mapped)
    return str(ipaddress.IPv6Network((parsed, 64), strict=False))


def budget_identity(principal_id: UUID) -> str:
    """Return the shared budget key for one principal, whatever credential it presented."""
    return f"principal:{principal_id}"


def _request_budget_key(request: Request) -> str:
    """Charge a request to its principal, so extra delegated credentials add no capacity."""
    identity = getattr(request.state, "budget_identity", None)
    if identity is not None:
        return identity
    return client_rate_key(request)


def oidc_start_rate_key(request: Request) -> str:
    """Keep ordinary provider sign-in from exhausting the local password fallback."""
    key = _request_budget_key(request)
    return key if "link" in request.query_params else f"oidc:{key}"


limiter = Limiter(key_func=_request_budget_key)

# Only colleagues reach a lab install. They import folders of files and zoom through long runs.
_LAB = os.getenv("FERMPLOT_LAB_INSTALL") == "1"
UPLOAD_LIMIT = os.getenv("RATE_LIMIT_UPLOAD", "60/minute" if _LAB else "5/minute")
STAGE_LIMIT = os.getenv("RATE_LIMIT_STAGE", "120/minute")
DATA_LIMIT = os.getenv("RATE_LIMIT_DATA", "100/minute")
WRITE_LIMIT = os.getenv("RATE_LIMIT_WRITE", "30/minute")
AUTH_LIMIT = os.getenv("RATE_LIMIT_AUTH", "60/minute")
# Linking and local sign-in both check the local password against this shared budget.
PASSWORD_SCOPE = "password-login"
LOGIN_LIMIT = os.getenv("RATE_LIMIT_LOGIN", "10/minute")
# Each sign-up request writes a row and mails an administrator.
ACCESS_REQUEST_LIMIT = os.getenv("RATE_LIMIT_ACCESS_REQUEST", "5/minute")
# Each forgot-password request may send a mail; a free budget floods one inbox.
PASSWORD_RESET_LIMIT = os.getenv("RATE_LIMIT_PASSWORD_RESET", "5/minute")
QUERY_LIMIT = os.getenv("RATE_LIMIT_QUERY", "120/minute" if _LAB else "20/minute")
EXPORT_LIMIT = os.getenv("RATE_LIMIT_EXPORT", "10/minute")

for name, value in [
    ("RATE_LIMIT_UPLOAD", UPLOAD_LIMIT),
    ("RATE_LIMIT_STAGE", STAGE_LIMIT),
    ("RATE_LIMIT_DATA", DATA_LIMIT),
    ("RATE_LIMIT_WRITE", WRITE_LIMIT),
    ("RATE_LIMIT_AUTH", AUTH_LIMIT),
    ("RATE_LIMIT_LOGIN", LOGIN_LIMIT),
    ("RATE_LIMIT_ACCESS_REQUEST", ACCESS_REQUEST_LIMIT),
    ("RATE_LIMIT_PASSWORD_RESET", PASSWORD_RESET_LIMIT),
    ("RATE_LIMIT_QUERY", QUERY_LIMIT),
    ("RATE_LIMIT_EXPORT", EXPORT_LIMIT),
]:
    try:
        _validate_rate_limit(value)
    except ValueError as e:
        raise ValueError(f"Invalid {name}={value!r}: {e}") from e
