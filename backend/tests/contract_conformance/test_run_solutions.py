"""Golden-contract read on a real run. The missing run is pinned by runs-86."""

import pytest

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID, WORKSPACE_ADMIN_USER_ID
from tests.contract_conformance._harness import authorized_headers, check_case, schema

pytestmark = pytest.mark.integration

PATH = "/api/runs/{run_id}/solutions"


@pytest.mark.parametrize("method", ["GET"])
def test_pin_solutions(method, series_study, authed_client, principal_factory):
    actor = principal_factory(
        "admin",
        id=WORKSPACE_ADMIN_USER_ID,
        principal_type="user",
        workspace_id=DEVELOPMENT_SANDBOX_ID,
    )
    client = authed_client(series_study, actor)
    run_id = str(series_study.run_ids[0])

    response = check_case(
        schema[PATH][method.lower()].Case(
            path_parameters={"run_id": run_id}, headers=authorized_headers(actor)
        ),
        client,
    )

    assert (response.status_code, response.json()) == (200, {"run_id": run_id, "solutions": []})
