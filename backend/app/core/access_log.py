"""Write HTTP access records without exposing request credentials."""

import logging
from urllib.parse import unquote

from starlette.types import Scope

from app.core.request_logging import RequestLogFields, json_logging_enabled

logger = logging.getLogger(__name__)
_TOKEN_PATHS = frozenset(
    {"/api/auth/invite", "/api/auth/password-reset", "/api/auth/oidc/callback"}
)


def _without_token_query(arg: object) -> object:
    if not isinstance(arg, str) or "?" not in arg:
        return arg
    path = arg.split("?", 1)[0]
    if unquote(path).rstrip("/") in _TOKEN_PATHS:
        return path
    return arg


class TextAccessLogFilter(logging.Filter):
    """Keep the native access record for text output and strip credential queries."""

    def filter(self, record: logging.LogRecord) -> bool:
        """Redact the text record or leave JSON access logging to the app."""
        if json_logging_enabled():
            return False
        if isinstance(record.args, tuple):
            record.args = tuple(_without_token_query(arg) for arg in record.args)
        return True


def install_access_log_redaction() -> None:
    """Filter uvicorn's built-in access logger."""
    logging.getLogger("uvicorn.access").addFilter(TextAccessLogFilter())


def route_template(scope: Scope) -> str:
    """Return the matched route without request-supplied path components."""
    # FastAPI keeps the included router's prefix on the effective route.
    route = scope.get("fastapi", {}).get("effective_route_context") or scope.get("route")
    path = getattr(route, "path", None)
    return path if isinstance(path, str) else "<unmatched>"


def log_request(scope: Scope, status: int, duration_ms: float) -> None:
    """Write one access record for the response."""
    logger.info(
        "HTTP request",
        extra={
            "http_request": RequestLogFields(
                scope["method"], route_template(scope), status, duration_ms
            )
        },
    )
