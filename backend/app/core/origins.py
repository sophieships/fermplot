"""Trusted browser origins, shared by CORS and by the CSRF check on unsafe methods.

``SameSite=Lax`` and ``httpOnly`` do not cover a request the browser treats as same-site
(a subdomain, a redirect chain), so every unsafe method must also name a trusted origin.
``TrustedOriginMiddleware`` applies :func:`untrusted_origin_reason` before any router runs.
"""

from __future__ import annotations

import logging
import os
from urllib.parse import urlsplit

from fastapi import HTTPException, Request, status

logger = logging.getLogger(__name__)

ALLOWED_ORIGINS_ENV = "ALLOWED_ORIGINS"
DEFAULT_ALLOWED_ORIGINS = "http://localhost:3100"
UNTRUSTED_ORIGIN_DETAIL = {"code": "untrusted_origin"}


def allowed_origins() -> list[str]:
    """Return the configured browser origins allowed to send credentials.

    Trailing slashes are stripped so an entry compares equal to the ``Origin`` header.
    """
    raw_value = os.getenv(ALLOWED_ORIGINS_ENV, DEFAULT_ALLOWED_ORIGINS)
    return [origin.strip().rstrip("/") for origin in raw_value.split(",") if origin.strip()]


def _origin_of(url: str) -> str | None:
    """Return the scheme-and-authority prefix of an absolute URL."""
    parts = urlsplit(url)
    if not parts.scheme or not parts.netloc:
        return None
    return f"{parts.scheme}://{parts.netloc}"


def _declared_origin(request: Request) -> str | None:
    """Return the origin the browser attributes this request to, or ``None`` if unreadable.

    ``Referer`` is the fallback because some browser flows omit ``Origin`` on same-origin
    requests. ``None`` means a header was present and unparseable, not "no browsing
    context"; use ``_declares_a_browsing_context`` for that.
    """
    origin = request.headers.get("origin")
    if origin:
        return origin.rstrip("/")
    referer = request.headers.get("referer")
    return _origin_of(referer) if referer else None


def _declares_a_browsing_context(request: Request) -> bool:
    """Return whether the request claims to come from a page at all."""
    return request.headers.get("origin") is not None or request.headers.get("referer") is not None


def _self_origin(request: Request) -> str | None:
    """Return this deployment's own origin as the client sees it.

    The frontend is served from the same host behind nginx, so the browser's own origin
    is trusted even when ``ALLOWED_ORIGINS`` omits it (a same-origin request skips CORS).
    """
    host = request.headers.get("host")
    if not host:
        return None
    forwarded_scheme = request.headers.get("x-forwarded-proto")
    # A chain of proxies appends; the client-facing scheme is the first entry.
    scheme = forwarded_scheme.split(",")[0].strip() if forwarded_scheme else request.url.scheme
    if not scheme:
        return None
    return f"{scheme}://{host}"


def untrusted_origin_reason(request: Request) -> str | None:
    """Decide whether the browsing context a request declares is one to trust.

    A request that declares no origin is trusted: that is an API client with a Bearer
    token and no ambient cookie. One that does declare a context must produce a trusted
    origin, including ``Origin: null`` and an unparseable ``Referer``.

    Returns:
        ``None`` when the request may proceed, otherwise a reason for the operator log.
        Every refusal is the same 403 ``untrusted_origin``.
    """
    if not _declares_a_browsing_context(request):
        return None

    origin = _declared_origin(request)
    if origin is None:
        # A header was sent and could not be parsed. Admitting it would make the only CSRF
        # control fail open on the one input an attacker chooses.
        return (
            "it declared a browsing context with no readable origin "
            f"(origin={request.headers.get('origin')!r}, "
            f"referer={request.headers.get('referer')!r})"
        )

    trusted = set(allowed_origins())
    self_origin = _self_origin(request)
    if self_origin is not None:
        trusted.add(self_origin)
    if origin in trusted:
        return None
    return f"cross-origin request from origin {origin}"


def require_trusted_origin(request: Request) -> None:
    """Refuse a cross-origin browser request as an explicit route dependency.

    ``TrustedOriginMiddleware`` already covers every unsafe method; this is for a route
    that mutates on a safe method, which the middleware cannot know about.

    Raises:
        HTTPException: 403 ``untrusted_origin``.
    """
    reason = untrusted_origin_reason(request)
    if reason is None:
        return
    logger.warning("Refused a request to %s: %s", request.url.path, reason)
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=UNTRUSTED_ORIGIN_DETAIL,
    )
