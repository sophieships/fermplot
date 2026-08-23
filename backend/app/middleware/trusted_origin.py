"""Origin check for every unsafe method, applied once, before any route runs.

Wave 1 made the session cookie ambient on every ``/api`` path. A per-router
dependency covered the auth and users routers and left roughly thirty other
mutating routes to ``SameSite=Lax`` alone (GitHub issue #515). A middleware over
the unsafe methods is the mechanism the next router cannot forget to declare:
``POST``/``PUT``/``PATCH``/``DELETE`` are checked here; ``GET``, ``HEAD`` and
``OPTIONS`` are not — CORS is the control for reads, and the preflight must
reach ``CORSMiddleware`` untouched, which it does because this sits *inside*
CORS in the middleware stack (see ``app.main``).
"""

from __future__ import annotations

import logging

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.origins import UNTRUSTED_ORIGIN_DETAIL, untrusted_origin_reason

logger = logging.getLogger(__name__)

UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


class TrustedOriginMiddleware:
    """Refuse an unsafe request whose declared browsing origin is not trusted.

    Pure ASGI rather than ``BaseHTTPMiddleware`` so the request body is never
    read or buffered here — uploads stream through untouched — and a refusal
    costs a header read, not a full request wrapper. The 403 body is exactly
    what the per-route dependency answered, so clients see no change.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Answer 403 ``untrusted_origin`` for a refused request, else pass through."""
        if scope["type"] != "http" or scope["method"] not in UNSAFE_METHODS:
            await self.app(scope, receive, send)
            return

        request = Request(scope)
        reason = untrusted_origin_reason(request)
        if reason is None:
            await self.app(scope, receive, send)
            return

        logger.warning("Refused a request to %s: %s", request.url.path, reason)
        response = JSONResponse(status_code=403, content={"detail": UNTRUSTED_ORIGIN_DETAIL})
        await response(scope, receive, send)
