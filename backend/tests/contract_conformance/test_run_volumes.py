"""Golden-contract requests for a run's volume-source routes on a real run.

The missing-run half of each pair is pinned in ``_runs_cases.py`` (runs-83 to runs-85).
"""

from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID, WORKSPACE_ADMIN_USER_ID
from app.models.domain import MeasurementType
from tests.contract_conformance._harness import authorized_headers, check_case, schema

pytestmark = pytest.mark.integration

PATH = "/api/runs/{run_id}/volume-source"


@pytest.mark.parametrize("method", ["GET", "PUT", "DELETE"])
def test_pin_volume_source(method, series_study, authed_client, principal_factory):
    actor = principal_factory(
        "admin",
        id=WORKSPACE_ADMIN_USER_ID,
        principal_type="user",
        workspace_id=DEVELOPMENT_SANDBOX_ID,
    )
    client = authed_client(series_study, actor)
    headers = {**authorized_headers(actor), "Idempotency-Key": str(uuid4())}
    run_id = series_study.run_ids[0]
    kwargs: dict[str, Any] = {"path_parameters": {"run_id": str(run_id)}, "headers": headers}
    if method == "PUT":
        with Session(series_study.engine) as db:
            metric_id = db.scalar(
                select(MeasurementType.id).where(MeasurementType.quantity_kind == "volume")
            )
        kwargs.update(
            body={"source": "controller", "metric_id": str(metric_id)},
            media_type="application/json",
        )

    response = check_case(schema[PATH][method.lower()].Case(**kwargs), client)

    if method == "GET":
        assert response.status_code == 200, response.text
        assert response.json()["run_id"] == str(run_id)
        assert response.json()["volume_source"] is None
    else:
        assert response.status_code == 200, response.text
        assert response.json()["result"]["id"] == str(run_id)
