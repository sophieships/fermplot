"""Per-request audit context middleware."""

from __future__ import annotations

from uuid import uuid4

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from app.core.rate_limit import _get_client_ip


class AuditContextMiddleware(BaseHTTPMiddleware):
    """Attach request metadata used by audit logging.

    ``client_ip`` is resolved the way the rate limiter keys (``X-Real-IP``, then the
    nearest ``X-Forwarded-For`` hop, then the socket peer): behind nginx the peer is
    always the docker gateway.
    """

    async def dispatch(self, request: Request, call_next) -> Response:
        """Populate request.state and expose the request ID in the response."""
        request_id = str(uuid4())
        request.state.request_id = request_id
        request.state.client_ip = _get_client_ip(request) or ""
        request.state.user_agent = request.headers.get("user-agent", "")

        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response
