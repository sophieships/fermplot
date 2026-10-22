"""The uvicorn access log keeps the request path and status but not invite or reset tokens."""

import logging

import pytest

import app.main  # noqa: F401 - importing the app installs the access-log filter


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        (
            "/api/auth/invite?token=eyJ.MARKER.sig",
            '10.0.0.1:5000 - "GET /api/auth/invite?token=REDACTED HTTP/1.1" 200',
        ),
        (
            "/api/auth/password-reset?lang=en&token=eyJ.MARKER.sig&x=1",
            '10.0.0.1:5000 - "GET /api/auth/password-reset?lang=en&token=REDACTED&x=1 HTTP/1.1" 200',
        ),
        (
            "/api/runs?limit=5",
            '10.0.0.1:5000 - "GET /api/runs?limit=5 HTTP/1.1" 200',
        ),
    ],
)
def test_access_log_line_redacts_token(
    caplog: pytest.LogCaptureFixture, path: str, expected: str
) -> None:
    access_logger = logging.getLogger("uvicorn.access")
    with caplog.at_level(logging.INFO, logger="uvicorn.access"):
        access_logger.info(
            '%s - "%s %s HTTP/%s" %d', "10.0.0.1:5000", "GET", path, "1.1", 200
        )

    assert [record.getMessage() for record in caplog.records] == [expected]
