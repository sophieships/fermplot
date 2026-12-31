"""Golden-contract requests for calibrations on a real run."""

import pytest

from tests.contract_conformance._harness import authorized_headers, send
from tests.contract_conformance._run_calibrations_cases import (
    CALIBRATION,
    CALIBRATIONS,
    optical_density_metric,
)

pytestmark = pytest.mark.integration


def test_a_calibration_is_declared_read_and_removed(series_study, authed_client):
    client = authed_client(series_study)
    headers = authorized_headers(series_study.actor)
    run_id = str(series_study.run_ids[0])
    path = {"run_id": run_id, "metric_id": optical_density_metric(series_study)}

    declared = send(
        client,
        headers,
        f"PUT {CALIBRATION}",
        path=path,
        body={"g_per_l_per_unit": 0.35, "note": "lab curve"},
    )
    read = send(client, headers, f"GET {CALIBRATIONS}", path=path)
    removed = send(client, headers, f"DELETE {CALIBRATION}", path=path)

    for response in (declared, read, removed):
        assert response.status_code == 200, response.text
    (calibration,) = read.json()["calibrations"]
    assert (calibration["metric"]["code"], calibration["g_per_l_per_unit"]) == ("od_600", 0.35)
    for response in (declared, removed):
        result = response.json()["result"]
        assert (result["kind"], result["id"]) == ("run", run_id)
