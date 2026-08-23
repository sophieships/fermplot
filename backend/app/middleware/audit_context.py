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

    ``client_ip`` is the visitor's address as the deployment's own proxies
    report it (``X-Real-IP``, then the nearest ``X-Forwarded-For`` hop, then
    the socket peer — the same resolution the rate limiter keys on), not the
    socket peer alone: behind the two nginx hops the peer is always the docker
    gateway, and an audit row that names 172.18.0.1 for every actor records
    nothing about where a change came from.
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
