"""Cache directive for every response a delegated credential receives."""

from __future__ import annotations

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.delegated_credentials import NO_STORE

DELEGATED_PRINCIPAL_STATE = "delegated_principal"


class DelegatedNoStoreMiddleware:
    """Stamp ``no-store`` on the response after the endpoint has built it.

    An injected ``Response`` is discarded by any endpoint that returns its own, and a
    conditional handler writes its own ``Cache-Control`` over whatever the guard set, so
    the header is applied here — at ``http.response.start``, where nothing downstream can
    drop or overwrite it.

    Pure ASGI rather than ``BaseHTTPMiddleware`` so no response body is buffered.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Pass the request through, stamping the directive on a delegated response."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        state = scope.setdefault("state", {})

        async def stamped(message: Message) -> None:
            if message["type"] == "http.response.start" and DELEGATED_PRINCIPAL_STATE in state:
                MutableHeaders(scope=message).update(NO_STORE)
            await send(message)

        await self.app(scope, receive, stamped)
