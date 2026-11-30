"""Golden-schema smoke requests through the overridden application client."""

import pytest
from hypothesis import given

from tests.contract_conformance._harness import (
    authorized_headers,
    check_case,
    registered,
    schema,
    settings,
)

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    "operation",
    [
        registered(schema[path]["get"])
        for path in (
            "/",
            "/health",
            "/api/capabilities",
            "/api/settings",
        )
    ],
)
def test_health(operation, series_study, authed_client):
    client = authed_client(series_study)

    @settings
    @given(case=operation.as_strategy(headers=authorized_headers(series_study.actor)))
    def exercise(case):
        check_case(case, client)

    exercise()
