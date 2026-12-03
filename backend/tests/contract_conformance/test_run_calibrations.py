"""Golden-contract requests for calibrations on a real run.

The missing-run halves are pinned as runs-92 through runs-94.
"""

from typing import Any
from uuid import uuid4

import pytest

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID, WORKSPACE_ADMIN_USER_ID
from tests.contract_conformance._harness import authorized_headers, check_case, schema
from tests.contract_conformance._run_calibrations_cases import (
    CALIBRATION,
    CALIBRATIONS,
    optical_density_metric,
    seed_calibration,
)

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("method", ["GET", "PUT", "DELETE"])
def test_pin_calibration(method, series_study, authed_client, principal_factory):
    actor = principal_factory(
        "admin",
        id=WORKSPACE_ADMIN_USER_ID,
        principal_type="user",
        workspace_id=DEVELOPMENT_SANDBOX_ID,
    )
    client = authed_client(series_study, actor)
    headers = {**authorized_headers(actor), "Idempotency-Key": str(uuid4())}
    run_id = str(series_study.run_ids[0])
    parameters = {"run_id": run_id, "metric_id": str(optical_density_metric(series_study))}
    path = CALIBRATIONS if method == "GET" else CALIBRATION
    kwargs: dict[str, Any] = {"path_parameters": parameters, "headers": headers}
    if method == "PUT":
        kwargs.update(
            body={"g_per_l_per_unit": 0.35, "note": "lab curve"}, media_type="application/json"
        )
    else:
        seed_calibration(client, parameters, headers)
        if method == "GET":
            kwargs["path_parameters"] = {"run_id": run_id}

    response = check_case(schema[path][method.lower()].Case(**kwargs), client)

    assert response.status_code == 200, response.text
    if method == "GET":
        (calibration,) = response.json()["calibrations"]
        assert (calibration["metric"]["code"], calibration["g_per_l_per_unit"]) == (
            "od_600",
            0.35,
        )
    else:
        result = response.json()["result"]
        assert (result["kind"], result["id"]) == ("run", run_id)
