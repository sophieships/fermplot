"""Golden-contract coverage for the global species catalogue."""

import pytest
from hypothesis import given

from tests.contract_conformance._harness import (
    authorized_headers,
    cases,
    check_case,
    operations,
    registered,
    settings,
)
from tests.contract_conformance._metrics_units_cases import catalogue_admin_fixture  # noqa: F401

pytestmark = pytest.mark.integration

OPERATIONS = operations(tag="species")


@pytest.mark.conformance_sweep
@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS])
def test_species(operation, series_study, catalogue_admin, authed_client, ids):
    client = authed_client(series_study, catalogue_admin)
    headers = authorized_headers(catalogue_admin)

    @settings
    @given(case=cases(operation, ids(series_study), headers=headers))
    def valid(case):
        check_case(case, client)

    valid()
