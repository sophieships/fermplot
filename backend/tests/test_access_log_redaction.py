"""The uvicorn access log keeps the request path and status but not invite or reset tokens."""

import importlib
import logging
from collections.abc import Iterator

import pytest
import uvicorn


class _Lines(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(record.getMessage())


@pytest.fixture
def access_lines(restored_logging) -> Iterator[list[str]]:
    # Same order as a real start: uvicorn.Config configures logging (propagate=False on
    # uvicorn.access), then the app module is imported.
    uvicorn.Config("app.main:app").configure_logging()
    importlib.import_module("app.main")
    handler = _Lines()
    access_logger = logging.getLogger("uvicorn.access")
    access_logger.addHandler(handler)
    try:
        yield handler.lines
    finally:
        access_logger.removeHandler(handler)


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        (
            "/api/auth/oidc/callback?code=MARKER&state=MARKER",
            '10.0.0.1:5000 - "GET /api/auth/oidc/callback HTTP/1.1" 200',
        ),
        (
            "/api/auth/invite?token=eyJ.MARKER.sig",
            '10.0.0.1:5000 - "GET /api/auth/invite HTTP/1.1" 200',
        ),
        (
            "/api/auth/password-reset?lang=en&token=eyJ.MARKER.sig&x=1",
            '10.0.0.1:5000 - "GET /api/auth/password-reset HTTP/1.1" 200',
        ),
        (
            "/api/auth/invite?token=eyJ.MARKER.first&token=eyJ.MARKER.second",
            '10.0.0.1:5000 - "GET /api/auth/invite HTTP/1.1" 200',
        ),
        (
            "/api/auth/password-reset?%74oken=eyJ.MARKER.sig",
            '10.0.0.1:5000 - "GET /api/auth/password-reset HTTP/1.1" 200',
        ),
        (
            "/api/auth/invite/?token=eyJ.MARKER.sig",
            '10.0.0.1:5000 - "GET /api/auth/invite/ HTTP/1.1" 200',
        ),
        (
            "/api/runs?limit=5&token=kept",
            '10.0.0.1:5000 - "GET /api/runs?limit=5&token=kept HTTP/1.1" 200',
        ),
    ],
)
def test_access_log_line_drops_token_query(
    access_lines: list[str], path: str, expected: str
) -> None:
    logging.getLogger("uvicorn.access").info(
        '%s - "%s %s HTTP/%s" %d', "10.0.0.1:5000", "GET", path, "1.1", 200
    )

    assert access_lines == [expected]
