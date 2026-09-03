"""Per-request audit context middleware."""

from __future__ import annotations

import logging
from uuid import uuid4

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from app.core.rate_limit import _get_client_ip

logger = logging.getLogger(__name__)


class AuditContextMiddleware(BaseHTTPMiddleware):
    """Attach request metadata used by audit logging.

    ``client_ip`` is resolved the way the rate limiter keys (``X-Real-IP``, then the
    nearest ``X-Forwarded-For`` hop, then the socket peer): behind nginx the peer is
    always the docker gateway.
    """

    async def dispatch(self, request: Request, call_next) -> Response:
        """Populate request.state and expose the request ID in the response."""
        request_id = str(uuid4())
        try:
            request.state.request_id = request_id
        except AttributeError:
            logger.error("Cannot attach request_id to request.state", exc_info=True)

        try:
            request.state.client_ip = _get_client_ip(request) or ""
            request.state.user_agent = request.headers.get("user-agent", "")
        except AttributeError:
            logger.error(
                "Failed to populate audit context for request %s",
                request_id,
                exc_info=True,
            )

        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response
