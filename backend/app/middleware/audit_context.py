"""Per-request audit context middleware."""

from __future__ import annotations

from time import perf_counter
from uuid import uuid4

from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.access_log import log_request
from app.core.rate_limit import _get_client_ip
from app.core.request_logging import (
    RequestLogContext,
    attach_exception_request_id,
    json_logging_enabled,
    request_id_context,
)


class AuditContextMiddleware:
    """Attach request metadata used by audit logging.

    ``client_ip`` is resolved the way the rate limiter keys (``X-Real-IP``, then the
    nearest ``X-Forwarded-For`` hop, then the socket peer): behind nginx the peer is
    always the docker gateway.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Populate audit metadata and share the request ID with the response and logs."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = str(uuid4())
        request = Request(scope)
        request.state.request_id = request_id
        request.state.client_ip = _get_client_ip(request) or ""
        request.state.user_agent = request.headers.get("user-agent", "")
        started = perf_counter() if json_logging_enabled() else None
        status: int | None = None
        completed: float | None = None

        async def send_with_request_id(message: Message) -> None:
            nonlocal status, completed
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["X-Request-ID"] = request_id
                status = message["status"]
            if message["type"] != "http.response.body" or message.get("more_body", False):
                await send(message)
                return

            # Uvicorn can schedule the next pipelined request inside this send.
            send_token = request_id_context.set(None)
            try:
                await send(message)
            finally:
                request_id_context.reset(send_token)
            if started is not None:
                completed = perf_counter()

        context = RequestLogContext(request_id)
        token = request_id_context.set(context)
        try:
            await self.app(scope, receive, send_with_request_id)
        except BaseException as exc:
            attach_exception_request_id(exc)
            raise
        finally:
            try:
                if started is not None and status is not None:
                    duration_ms = round(((completed or perf_counter()) - started) * 1000, 3)
                    log_request(scope, status, duration_ms)
            finally:
                context.request_id = ""
                request_id_context.reset(token)
