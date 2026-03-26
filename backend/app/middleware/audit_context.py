"""Per-request audit context middleware."""

from __future__ import annotations

import logging
from uuid import uuid4

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

logger = logging.getLogger(__name__)


class AuditContextMiddleware(BaseHTTPMiddleware):
    """Attach request metadata used by audit logging."""

    async def dispatch(self, request: Request, call_next) -> Response:
        """Populate request.state and expose the request ID in the response."""
        request_id = str(uuid4())
        try:
            request.state.request_id = request_id
        except AttributeError:
            logger.error("Cannot attach request_id to request.state", exc_info=True)

        try:
            request.state.client_ip = request.client.host if request.client else ""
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
