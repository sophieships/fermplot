"""Golden-contract refusals from settings, template and query body parsing."""

from uuid import uuid4

import pytest

from tests.contract_conformance._harness import authorized_headers, check_case, registered, schema
from tests.contract_conformance._misc_cases import _principal

pytestmark = pytest.mark.integration


@pytest.mark.xfail(strict=True, reason="#1561 undeclared-status: malformed JSON400")
def test_pin_setting_parser(series_study, authed_client):
    operation = schema["/api/settings/{key}"]["put"]
    actor = _principal(series_study, operation)
    case = operation.Case(path_parameters={"key": "default_timezone"}, body=b"\0" * 9,
                          media_type="application/json", headers=authorized_headers(actor))
    check_case(case, authed_client(series_study, actor), invalid_body=True)


@pytest.mark.xfail(strict=True, reason="#1606 contract-conformance body-schema: malformed template instantiation422")
def test_pin_template_parser(series_study, authed_client):
    operation = schema["/api/templates/{key}/instantiate"]["post"]
    case = operation.Case(path_parameters={"key": "run-comparison:v1"}, body=b"\0",
                          media_type="application/json", headers={**authorized_headers(series_study.actor),
                                                                  "Idempotency-Key": str(uuid4())})
    check_case(case, authed_client(series_study), invalid_body=True)


@pytest.mark.parametrize("suffix,payload", [
    pytest.param("instantiate", b"\0" * 13, id="instantiate", marks=pytest.mark.xfail(
        strict=True, reason="contract-conformance undeclared-status: template parser400; #1561")),
    pytest.param("preview", b"\0", id="preview", marks=pytest.mark.xfail(
        strict=True, reason="contract-conformance body-schema: malformed template preview422; #1606")),
])
def test_pin_template_parser_branches(suffix, payload, series_study, authed_client):
    operation = schema[f"/api/templates/{{key}}/{suffix}"]["post"]
    case = operation.Case(path_parameters={"key": "run-comparison:v1"}, body=payload,
                          media_type="application/json", headers={**authorized_headers(series_study.actor),
                                                                  "Idempotency-Key": str(uuid4())})
    check_case(case, authed_client(series_study), invalid_body=True)


@pytest.mark.parametrize("operation", [registered(schema[path]["post"]) for path in (
    "/api/scientific-queries", "/api/scientific-queries/estimate",
)])
@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: query parser400; issue TBD")
def test_pin_query_parser(operation, series_study, authed_client):
    case = operation.Case(body=b"\x80", media_type="application/json",
                          headers=authorized_headers(series_study.actor))
    check_case(case, authed_client(series_study), invalid_body=True)
