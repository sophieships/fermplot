"""Golden-contract coverage for the global analysis choice register."""

import pytest

from tests.contract_conformance._harness import check_case, operations, registered

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    "operation", [registered(operation) for operation in operations(tag="analysis-choices")]
)
def test_analysis_choices(operation, api_client, principal_factory):
    client = api_client(principal=principal_factory(roles=[]))
    response = check_case(operation.Case(headers={"authorization": ""}), client)
    assert response.status_code == 200
