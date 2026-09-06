"""Delegated policy at the edge: refuse a denied route, then mark what comes back."""

from __future__ import annotations

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.routing import Match
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.auth import workspace_enforcement_enabled
from app.core.delegated_credentials import NO_STORE
from app.core.delegated_policy import (
    ROUTE_DENIED_DETAIL,
    AmbiguousCredentials,
    allowance_for,
    presented_delegated_secret,
)

DELEGATED_PRINCIPAL_STATE = "delegated_principal"


def _matched_operation(scope: Scope) -> str | None:
    """Return the ``METHOD path`` the router will resolve, or ``None`` when it will not."""
    for route in scope["app"].routes:
        match, _ = route.matches(scope)
        if match is Match.FULL:
            return f"{scope['method']} {getattr(route, 'path_format', route.path)}"
    return None


class DelegatedPolicyMiddleware:
    """Answer a delegated request the route inventory refuses before its body is read.

    FastAPI decodes the request body before it solves any dependency, so a denied route
    reached with a malformed body answered 422 with the caller's own input echoed back
    rather than the flat refusal. Matching the route here — the same first-full-match the
    router performs — keeps a denied route from seeing an input at all.

    The same pass stamps ``no-store`` at ``http.response.start`` once the guard has
    resolved a principal, where no endpoint's own ``Response`` can drop or overwrite it.

    Pure ASGI rather than ``BaseHTTPMiddleware`` so no request or response body is read.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Refuse a denied delegated route, else pass through with the directive stamped."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        state = scope.setdefault("state", {})
        if self._denied(scope):
            response = JSONResponse(
                status_code=403, content={"detail": ROUTE_DENIED_DETAIL}, headers=NO_STORE
            )
            await response(scope, receive, send)
            return

        async def stamped(message: Message) -> None:
            if message["type"] == "http.response.start" and DELEGATED_PRINCIPAL_STATE in state:
                MutableHeaders(scope=message).update(NO_STORE)
            await send(message)

        await self.app(scope, receive, stamped)

    def _denied(self, scope: Scope) -> bool:
        """Report whether this request presents a delegated secret to a closed operation.

        Conflicting headers and a disabled workspace boundary are left to the guard, which
        answers 400 and 503 for them; neither reads a body.
        """
        if not workspace_enforcement_enabled():
            return False
        try:
            secret = presented_delegated_secret(Headers(scope=scope))
        except AmbiguousCredentials:
            return False
        if secret is None:
            return False
        operation = _matched_operation(scope)
        return operation is not None and allowance_for(operation) is None
