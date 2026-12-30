"""Golden-contract requests for a run's volume-source routes on a real run."""

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType
from tests.contract_conformance._harness import authorized_headers, send

pytestmark = pytest.mark.integration

PATH = "/api/runs/{run_id}/volume-source"


def test_a_volume_source_is_read_declared_and_removed(series_study, authed_client):
    client = authed_client(series_study)
    headers = authorized_headers(series_study.actor)
    path = {"run_id": series_study.run_ids[0]}
    with Session(series_study.engine) as db:
        metric_id = db.scalar(
            select(MeasurementType.id).where(MeasurementType.quantity_kind == "volume")
        )

    undeclared = send(client, headers, f"GET {PATH}", path=path)
    declared = send(
        client,
        headers,
        f"PUT {PATH}",
        path=path,
        body={"source": "controller", "metric_id": str(metric_id)},
    )
    removed = send(client, headers, f"DELETE {PATH}", path=path)

    assert undeclared.status_code == 200, undeclared.text
    assert undeclared.json()["volume_source"] is None
    for response in (declared, removed):
        assert response.status_code == 200, response.text
        assert response.json()["result"]["id"] == str(path["run_id"])
