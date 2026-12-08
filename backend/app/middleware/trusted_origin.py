"""Origin check for every unsafe method, applied once, before any route runs.

A per-router dependency left about thirty mutating routes to ``SameSite=Lax`` alone
(#515). ``GET``, ``HEAD`` and ``OPTIONS`` are not checked: the preflight must reach
``CORSMiddleware``, which is why this sits inside CORS in the stack (see ``app.main``).
"""

from __future__ import annotations

import logging
from collections.abc import Collection

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.origins import UNTRUSTED_ORIGIN_DETAIL, untrusted_origin_reason
from app.core.request_logging import json_logging_enabled

logger = logging.getLogger(__name__)

UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


class TrustedOriginMiddleware:
    """Refuse an unsafe request whose declared browsing origin is not trusted.

    Pure ASGI rather than ``BaseHTTPMiddleware`` so the request body is never read or
    buffered here and uploads stream through untouched.
    """

    def __init__(self, app: ASGIApp, allowed_hosts: Collection[str]) -> None:
        self.app = app
        self.allowed_hosts = frozenset(allowed_hosts)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Answer 403 ``untrusted_origin`` for a refused request, else pass through."""
        if scope["type"] != "http" or scope["method"] not in UNSAFE_METHODS:
            await self.app(scope, receive, send)
            return

        request = Request(scope)
        reason = untrusted_origin_reason(request, self.allowed_hosts)
        if reason is None:
            await self.app(scope, receive, send)
            return

        if json_logging_enabled():
            logger.warning("Refused a request: %s", reason)
        else:
            logger.warning("Refused a request to %s: %s", request.url.path, reason)
        response = JSONResponse(status_code=403, content={"detail": UNTRUSTED_ORIGIN_DETAIL})
        await response(scope, receive, send)
