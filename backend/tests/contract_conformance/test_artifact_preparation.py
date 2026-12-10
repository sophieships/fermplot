"""Golden-contract statuses for artifact preparation."""

from uuid import uuid4

import pytest

from tests.artifact_fixtures import _timeseries_spec
from tests.contract_conformance._harness import authorized_headers, check_case, schema

pytestmark = pytest.mark.integration


def test_pin_async_create(artifact_study, authed_client):
    """Async series creation answers its declared 202 receipt."""
    case = schema["/api/artifacts"]["post"].Case(
        body={"spec": _timeseries_spec(artifact_study)},
        media_type="application/json",
        headers={**authorized_headers(artifact_study.actor), "Idempotency-Key": str(uuid4())},
    )
    response = check_case(case, authed_client(artifact_study))
    assert (response.status_code, response.json()["operation"]) == (202, "artifacts.create")
