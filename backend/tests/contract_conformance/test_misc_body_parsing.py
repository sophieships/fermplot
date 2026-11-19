"""Golden-contract refusals from template body parsing."""

import pytest

from tests.contract_conformance._harness import check_case, schema
from tests.contract_conformance._misc_cases import template_case

pytestmark = pytest.mark.integration


@pytest.mark.xfail(strict=True, reason="#1606 contract-conformance body-schema: malformed template body422")
@pytest.mark.parametrize("path", ["/api/templates/{key}/instantiate", "/api/templates/{key}/preview"])
def test_pin_template_parser(path, series_study, authed_client):
    case = template_case(schema[path]["post"], series_study, b"\0")
    check_case(case, authed_client(series_study), invalid_body=True)
