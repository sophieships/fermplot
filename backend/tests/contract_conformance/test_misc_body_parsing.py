"""Golden-contract pins for browser reports and template body parsing."""

import pytest

from tests.contract_conformance._harness import check_case, registered, schema
from tests.contract_conformance._misc_cases import template_case

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("operation", [registered(schema["/api/browser-errors"]["post"])])
def test_pin_browser_report(operation, client):
    case = operation.Case(
        body={
            "kind": "uncaught_error",
            "message": "TypeError",
            "route": "/login",
            "browser_time": "2026-11-29T09:00:00Z",
        },
        media_type="application/json",
    )
    response = check_case(case, client)

    assert response.status_code == 204
    assert response.content == b""


@pytest.mark.parametrize(
    "path", ["/api/templates/{key}/instantiate", "/api/templates/{key}/preview"]
)
def test_pin_template_parser(path, series_study, authed_client):
    case = template_case(schema[path]["post"], series_study, b"\0")
    check_case(case, authed_client(series_study), invalid_body=True)
