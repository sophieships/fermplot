"""Opening declaration removals against the golden response schemas."""

from uuid import uuid4

import pytest

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID, WORKSPACE_ADMIN_USER_ID
from tests.contract_conformance._harness import authorized_headers, check_case, registered, schema

pytestmark = pytest.mark.integration

RUN = "/api/runs/{run_id}/opening-amounts/{species}"
EXPERIMENT = "/api/experiments/{experiment_id}/opening-amounts/{species}"


@pytest.mark.parametrize(
    "operation", [registered(schema[path]["delete"]) for path in (RUN, EXPERIMENT)]
)
@pytest.mark.parametrize("missing", [None, "parent", "species"])
def test_remove_opening_amount(operation, missing, series_study, authed_client, principal_factory):
    actor = principal_factory(
        "admin",
        id=WORKSPACE_ADMIN_USER_ID,
        principal_type="user",
        workspace_id=DEVELOPMENT_SANDBOX_ID,
    )
    client = authed_client(series_study, actor)
    headers = authorized_headers(actor)
    if operation.path == RUN:
        parent = "run_id"
        target = series_study.run_ids[0]
    else:
        parent = "experiment_id"
        target = series_study.experiment_id
    collection = operation.path.removesuffix("/{species}").format(**{parent: target})
    seed = client.put(
        collection,
        json={"species": "product", "reason": "Absent from the starting medium."},
        headers={**headers, "Idempotency-Key": str(uuid4())},
    )
    assert seed.status_code == 200, seed.text
    case = operation.Case(
        path_parameters={
            parent: str(uuid4() if missing == "parent" else target),
            "species": "glucose" if missing == "species" else "product",
        },
        headers={**headers, "Idempotency-Key": str(uuid4())},
    )
    response = check_case(case, client)
    if missing:
        assert (response.status_code, response.json()) == (404, {"detail": {"code": "not_found"}})
    else:
        assert response.status_code == 200, response.text
        assert response.json()["result"]["id"] == str(target)
