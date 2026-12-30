"""Golden-contract pins for browser reports."""

import pytest

from tests.contract_conformance._harness import check_case, registered, schema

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
