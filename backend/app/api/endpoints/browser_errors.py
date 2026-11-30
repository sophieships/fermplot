"""Accept bounded browser error reports from signed-in and signed-out pages."""

import logging

from fastapi import APIRouter, Request, Response, status

from app.api.command_routes import BodyLimit, no_store_route
from app.api.refusals import coded_refusal, refusal_responses
from app.core.rate_limit import WRITE_LIMIT, client_rate_key, limiter
from app.schemas.browser_errors import BrowserErrorReport

logger = logging.getLogger(__name__)

_TOO_LARGE = "browser_error_report_too_large"
router = APIRouter(
    route_class=no_store_route(
        "invalid_browser_error_report",
        max_body=BodyLimit(4096, _TOO_LARGE),
    )
)


@router.post(
    "/browser-errors",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    responses=refusal_responses(413, "The report exceeds 4 KiB", coded_refusal(_TOO_LARGE)),
)
@limiter.limit(WRITE_LIMIT, key_func=client_rate_key)
def report_browser_error(request: Request, report: BrowserErrorReport) -> Response:
    """Record the error kind, page template and available failed-call metadata."""
    logger.warning(
        "Browser error kind=%s route=%s http_status=%s failed_request_id=%s",
        report.kind,
        report.route,
        report.http_status,
        report.failed_request_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
