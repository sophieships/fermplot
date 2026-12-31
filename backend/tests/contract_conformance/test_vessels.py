"""Pinned golden-contract requests for each vessel operation."""

from uuid import uuid4

import pytest

from tests.contract_conformance._harness import check_case, operations, registered
from tests.test_vessels_api import VESSEL, _create
from tests.test_vessels_api import headers as headers
from tests.unit_resolution_support import gas_flow_ingest_env as gas_flow_ingest_env

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    "operation", [registered(operation) for operation in operations(tag="vessels")]
)
def test_vessel_operation(operation, client, headers):
    path = {}
    extra = {"Idempotency-Key": str(uuid4())}
    if "{vessel_id}" in operation.path:
        created = _create(client, headers)
        path["vessel_id"] = created.json()["result"]["id"]
        extra["If-Match"] = created.headers["ETag"]
    if "{run_id}" in operation.path:
        path["run_id"] = str(uuid4())
    body = (
        {"vessel_id": None}
        if path.get("run_id") and operation.method == "put"
        else VESSEL
        if operation.method in {"post", "put"}
        else None
    )
    response = check_case(
        operation.Case(
            path_parameters=path,
            headers={**headers, **extra},
            **({"body": body, "media_type": "application/json"} if body is not None else {}),
        ),
        client,
    )
    expected = 404 if path.get("run_id") else 201 if operation.method == "post" else 200
    assert response.status_code == expected, response.text
