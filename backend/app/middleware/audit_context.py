"""Per-request audit context middleware."""

from __future__ import annotations

from uuid import uuid4

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response


class AuditContextMiddleware(BaseHTTPMiddleware):
    """Attach request metadata used by audit logging."""

    async def dispatch(self, request: Request, call_next) -> Response:
        """Populate request.state and expose the request ID in the response."""
        request_id = str(uuid4())
        request.state.request_id = request_id
        request.state.client_ip = request.client.host if request.client else ""
        request.state.user_agent = request.headers.get("user-agent", "")

        response: Response | None = None
        try:
            response = await call_next(request)
        finally:
            if response is not None:
                response.headers["X-Request-ID"] = request_id

        return response
