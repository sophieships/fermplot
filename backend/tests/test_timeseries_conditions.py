"""Published time series condition evidence."""

from uuid import uuid4

import pytest

from tests.artifact_fixtures import _put, _timeseries_spec
from tests.artifact_fixtures import series_study as series_study
from tests.report_publication_fixtures import _artifact, _pin, _published

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("series_study", [((1.0, 3.0, 5.0),) * 12], indirect=True)
def test_a_published_chart_freezes_the_planned_or_recorded_condition(series_study, monkeypatch):
    monkeypatch.setenv("FEATURE_REPORTS_ENABLED", "true")
    client, experiment_id = series_study.client, series_study.experiment_id
    path = f"/api/experiments/{experiment_id}"
    factors = _put(
        client,
        experiment_id,
        "factors",
        {
            "factors": [
                {
                    "name": "Methanol setpoint",
                    "kind": "numeric",
                    "unit_id": str(series_study.catalogue["unit_id"]),
                    "position": 1,
                }
            ]
        },
    )
    assert factors.status_code == 200, factors.text
    factor = client.get(f"{path}/factors").json()["factors"][0]["id"]
    units = {
        unit["current_run_id"]: unit["id"]
        for unit in client.get(f"{path}/design-units").json()["units"]
    }
    doses = ["10", "2", "20", "0.5", "10.0", "2", "20", "0.5", "10", "2", "20", "0.5"]
    assignments = [
        {
            "unit_id": units[str(run_id)],
            "factor_id": factor,
            "kind": "planned",
            "value_numeric": dose,
        }
        for run_id, dose in zip(series_study.run_ids, doses, strict=True)
    ]
    first, second = assignments[:2]
    assignments[1] = {**second, "kind": "recorded", "provenance": "Log"}
    assigned = _put(
        client,
        experiment_id,
        "conditions",
        {
            "assignments": [
                *assignments,
                {**first, "kind": "recorded", "value_numeric": "9", "provenance": "Log"},
            ]
        },
    )
    assert assigned.status_code == 200, assigned.text
    chart, captured = _artifact(series_study, _timeseries_spec(series_study))
    board = client.post(
        "/api/boards",
        headers={"Idempotency-Key": str(uuid4())},
        json={
            "mode": "document",
            "title": "Titer study",
            "items": [
                {
                    "item_key": "chart",
                    "artifact_id": chart["id"],
                    "binding": "pinned",
                    "pinned_materialization_id": captured["id"],
                }
            ],
        },
    )
    assert board.status_code == 201, board.text
    published = _published(
        series_study, [_pin("chart", chart, captured)], board=board.json()["result"]["id"]
    )
    publication_id = published.json()["result"]["id"]

    changed = _put(
        client,
        experiment_id,
        "conditions",
        {"assignments": [{**first, "value_numeric": "20"}]},
    )
    assert changed.status_code == 200, changed.text
    saved = client.get(f"/api/artifact-materializations/{captured['id']}")
    assert saved.status_code == 200, saved.text
    assert saved.json()["freshness"]["data_state"] == "stale"
    edition = client.get(f"/api/report-publications/{publication_id}")
    assert edition.status_code == 200, edition.text
    (item,) = edition.json()["manifest"]["items"]
    assert item["payload_hash"] == captured["payload_hash"]
    conditions = [series["run_condition"] for series in item["payload"]["series"]]
    assert [condition["order"] for condition in conditions] == [[10], [2], [20], [0.5]] * 3
    assert conditions[0]["label"] == "Methanol setpoint: 10 g/L-report"
    assert conditions[1]["label"] == "Methanol setpoint: 2 g/L-report"
    keys = [condition["key"] for condition in conditions]
    assert len(set(keys)) == 4
    assert keys == keys[:4] * 3
