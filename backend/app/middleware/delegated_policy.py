"""Delegated policy at the edge: authenticate before the body is read, then mark what comes back."""

from __future__ import annotations

from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.refusals import refusal_response
from app.core.delegated_policy import (
    resolve_delegated_request,
    selects_delegated_authentication,
)
from app.kernel.refusals import Refusal
from app.kernel.wire import NO_STORE

DELEGATED_PRINCIPAL_STATE = "delegated_principal"
WEBSOCKET_POLICY_VIOLATION = 1008


class DelegatedPolicyMiddleware:
    """Settle every delegated request at the edge, where no body has been decoded yet.

    FastAPI decodes a request body before it solves any dependency, so authentication
    left to a dependency lets an unusable credential reach validation and answer 422 with
    the caller's own input echoed back. Authenticating and authorizing here — against the
    same first-full-match the router performs — means a credential the inventory does not
    open never sees an input, and every refusal carries the private, unstored directive.

    The same pass stamps ``no-store`` at ``http.response.start`` once a principal is
    resolved, where no endpoint's own ``Response`` can drop or overwrite it.

    Pure ASGI rather than ``BaseHTTPMiddleware`` so no request or response body is read.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Answer a delegated request the policy refuses, else pass it on stamped."""
        if scope["type"] == "websocket":
            if selects_delegated_authentication(Headers(scope=scope)):
                await send({"type": "websocket.close", "code": WEBSOCKET_POLICY_VIOLATION})
                return
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http" or not selects_delegated_authentication(Headers(scope=scope)):
            await self.app(scope, receive, send)
            return
        state = scope.setdefault("state", {})
        try:
            principal = await run_in_threadpool(resolve_delegated_request, Request(scope))
        except HTTPException as refusal:
            response = JSONResponse(
                status_code=refusal.status_code,
                content={"detail": refusal.detail},
                headers=refusal.headers,
            )
            await response(scope, receive, send)
            return
        except Refusal as refusal:
            await refusal_response(refusal)(scope, receive, send)
            return
        state[DELEGATED_PRINCIPAL_STATE] = principal

        async def stamped(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message).update(NO_STORE)
            await send(message)

        await self.app(scope, receive, stamped)
