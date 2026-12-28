"""Bounded input and page-route normalization for browser error reports."""

from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import UUID4, Field, field_validator
from starlette.routing import compile_path

from app.schemas.common import Closed, JsonInteger, TimestampText

_PAGE_ROUTES = (
    "/",
    "/admin/access-requests",
    "/analytics",
    "/analytics/compare",
    "/artifacts",
    "/artifacts/{id}",
    "/boards",
    "/boards/{id}",
    "/data-library",
    "/data-library/metrics",
    "/data-library/source-profiles",
    "/data-library/source-profiles/{id}",
    "/data-library/source-profiles/{id}/batch",
    "/data-library/source-profiles/{id}/repair",
    "/demo",
    "/experiments",
    "/experiments/{id}",
    "/forgot-password",
    "/invite/accept",
    "/login",
    "/reports",
    "/reports/{publication_id}",
    "/request-access",
    "/reset-password",
    "/runs",
    "/runs/{id}",
    "/settings/agent-credentials",
    "/settings/audit-log",
    "/templates",
    "/upload",
)
_PAGE_PATTERNS = tuple((compile_path(route)[0], route) for route in _PAGE_ROUTES)


class BrowserErrorReport(Closed):
    """One uncaught browser error or failed API call."""

    kind: Literal["uncaught_error", "unhandled_rejection", "api_error"]
    message: Annotated[str, Field(max_length=500)]
    route: Annotated[str, Field(min_length=1, max_length=2048)]
    http_status: JsonInteger[Annotated[int, Field(strict=True, ge=100, le=599)]] | None = None
    failed_request_id: UUID4 | None = None
    browser_time: TimestampText

    @field_validator("route")
    @classmethod
    def _normalize_route(cls, route: str) -> str:
        path = urlsplit(route).path
        if path != "/":
            path = path.removesuffix("/")
        return next(
            (template for pattern, template in _PAGE_PATTERNS if pattern.fullmatch(path)),
            "<unmatched>",
        )
