"""Trusted browser origins, shared by CORS and by the CSRF check on unsafe methods.

``SameSite=Lax`` already stops a cross-site *form* POST from carrying the session
cookies, and ``httpOnly`` stops script from reading them. What neither covers is a
request the browser still treats as same-site — a subdomain a Lax cookie is sent
to, or a redirect chain — so every ``POST``/``PUT``/``PATCH``/``DELETE``
additionally requires the request to name an origin this deployment trusts.

The decision is :func:`untrusted_origin_reason`. ``TrustedOriginMiddleware``
(``app.middleware.trusted_origin``) applies it to every unsafe request before
any router runs; :func:`require_trusted_origin` wraps the same decision as a
FastAPI dependency for a route that wants the check in its own signature.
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

    Returns:
        The parsed ``ALLOWED_ORIGINS`` list, each entry without a trailing slash
        so it compares equal to the ``Origin`` header a browser actually sends.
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
    """Return the origin the browser attributes this request to.

    ``Referer`` is the fallback because a few browser flows omit ``Origin`` on
    same-origin requests.

    Returns:
        The declared origin, or ``None`` when a header was present but could not
        be read as one. Callers must not treat that ``None`` as "no browsing
        context" — use ``_declares_a_browsing_context`` for that question.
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

    The frontend is served from the same host as ``/api`` behind nginx, so a
    signed-in browser's own origin must be trusted whether or not the operator
    listed it in ``ALLOWED_ORIGINS`` — a same-origin request never goes through
    CORS, so that list can legitimately omit it.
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

    A request that declares no origin at all is trusted: that is an API client
    holding a Bearer token, which carries no ambient cookie another site could
    ride on. Anything that *does* declare a browsing context must produce a
    trusted origin — including an opaque ``Origin: null`` from a sandboxed
    frame, and a ``Referer`` too malformed to parse.

    Returns:
        ``None`` when the request may proceed, otherwise a one-line reason for
        the operator log. The reason is never sent to the client; every refusal
        is the same 403 ``untrusted_origin``.
    """
    if not _declares_a_browsing_context(request):
        return None

    origin = _declared_origin(request)
    if origin is None:
        # A header was sent and could not be parsed. That is a browsing context
        # whose origin is unreadable, not the absence of one — admitting it
        # would make the deployment's only CSRF control fail open, silently, on
        # the one input an attacker chooses.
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


async def require_trusted_origin(request: Request) -> None:
    """Refuse a cross-origin browser request as an explicit route dependency.

    ``TrustedOriginMiddleware`` already makes this decision for every unsafe
    method, so no router has to declare it. It stays available for a route that
    wants the check visible in its own signature — a safe method that
    nonetheless mutates, say, which the middleware cannot know about.

    Raises:
        HTTPException: 403 ``untrusted_origin`` when the declared origin is
            neither this deployment's own nor one of ``ALLOWED_ORIGINS``.
    """
    reason = untrusted_origin_reason(request)
    if reason is None:
        return
    logger.warning("Refused a request to %s: %s", request.url.path, reason)
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=UNTRUSTED_ORIGIN_DETAIL,
    )
