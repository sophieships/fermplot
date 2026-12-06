"""Published time series condition evidence."""

from uuid import uuid4

import pytest

from app.services import artifact_kinds
from tests.artifact_fixtures import _put, _timeseries_spec
from tests.artifact_fixtures import series_study as series_study
from tests.planning_fixtures import _planning_role, _transition, _unassign_command
from tests.report_publication_fixtures import _artifact, _pin, _published

pytestmark = pytest.mark.integration


def _condition_cells(study, name, values, *, position=1, levels=None):
    client, experiment_id = study.client, study.experiment_id
    path = f"/api/experiments/{experiment_id}"
    fields = (
        {"kind": "numeric", "dimensionless": True}
        if levels is None
        else {"kind": "categorical", "levels": levels}
    )
    factors = _put(
        client,
        experiment_id,
        "factors",
        {"factors": [{"name": name, "position": position, **fields}]},
    )
    assert factors.status_code == 200, factors.text
    factor = next(
        row["id"] for row in client.get(f"{path}/factors").json()["factors"] if row["name"] == name
    )
    units = {
        unit["current_run_id"]: unit["id"]
        for unit in client.get(f"{path}/design-units").json()["units"]
    }
    return [
        {
            "unit_id": units[str(run_id)],
            "factor_id": factor,
            "kind": "planned",
            "value_numeric" if levels is None else "value_categorical": value,
        }
        for run_id, value in zip(study.run_ids[: len(values)], values, strict=True)
    ]


def _assign(study, cells):
    response = _put(study.client, study.experiment_id, "conditions", {"assignments": cells})
    assert response.status_code == 200, response.text


def _publish_chart(study, chart, captured):
    board = study.client.post(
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
        study, [_pin("chart", chart, captured)], board=board.json()["result"]["id"]
    )
    return published.json()["result"]["id"]


def test_historical_chart_captures_conditions_and_can_be_published(series_study, monkeypatch):
    monkeypatch.setenv("FEATURE_REPORTS_ENABLED", "true")
    study = series_study
    _assign(study, _condition_cells(study, "pH", ["7", "8"]))
    _planning_role(study.engine, study.actor, "admin")
    archived = _transition(
        study.client, study.experiment_id, {"action": "archive", "reason": "Study closed"}
    )
    assert archived.status_code == 200, archived.text

    chart, captured = _artifact(study, _timeseries_spec(study))
    assert captured["freshness"]["data_state"] == "fresh"
    published_id = _publish_chart(study, chart, captured)
    report = study.client.get(f"/api/report-publications/{published_id}")
    assert report.status_code == 200, report.text
    (item,) = report.json()["manifest"]["items"]
    assert [series["run_condition"]["label"] for series in item["payload"]["series"]] == [
        "pH: 7 dimensionless",
        "pH: 8 dimensionless",
    ]


def test_first_assignments_stale_a_chart_captured_before_conditions(series_study):
    study = series_study
    cells = _condition_cells(study, "pH", ["7", "8"])
    _, captured = _artifact(study, _timeseries_spec(study))
    assert captured["freshness"]["data_state"] == "fresh"

    _assign(study, cells)
    saved = study.client.get(f"/api/artifact-materializations/{captured['id']}")
    assert saved.status_code == 200, saved.text
    assert saved.json()["freshness"]["reasons"] == ["condition_changed"]


@pytest.mark.parametrize(
    ("legacy", "data_state", "reasons"),
    [(False, "fresh", []), (True, "stale", ["context_changed"])],
    ids=["condition-pins", "study-context-pin"],
)
def test_chart_freshness_after_editing_an_unplotted_run_condition(
    series_study, monkeypatch, legacy, data_state, reasons
):
    study = series_study
    cells = _condition_cells(study, "pH", ["7", "8"])
    _assign(study, cells)
    spec = _timeseries_spec(study)
    spec["query"]["run_ids"] = [str(study.run_ids[0])]
    if legacy:
        original = artifact_kinds.prepare_timeseries
        home = study.client.get(f"/api/experiments/{study.experiment_id}").json()

        def prepare_legacy(*args):
            payload, edges, manifest, extra = original(*args)
            del manifest["selection"]["run_condition_keys"]
            edges.append(
                {
                    "edge_kind": "experiment",
                    "experiment_id": study.experiment_id,
                    "context_revision": int(home["context_revision"]),
                    "catalogue_epoch": manifest["catalogue_epoch"],
                }
            )
            return payload, edges, manifest, extra

        monkeypatch.setattr(artifact_kinds, "prepare_timeseries", prepare_legacy)
    chart, captured = _artifact(study, spec)
    assert captured["freshness"]["data_state"] == "fresh"

    _assign(study, [{**cells[1], "value_numeric": "9"}])

    saved = study.client.get(f"/api/artifact-materializations/{captured['id']}")
    assert saved.status_code == 200, saved.text
    freshness = saved.json()["freshness"]
    assert freshness["data_state"] == data_state
    assert freshness["reasons"] == reasons
    listed = study.client.get("/api/artifacts", params={"freshness": data_state})
    assert listed.status_code == 200, listed.text
    assert [item["id"] for item in listed.json()["items"]] == [chart["id"]]


def test_renaming_a_plotted_condition_level_makes_the_chart_stale(series_study):
    study = series_study
    (cell,) = _condition_cells(study, "Feed", ["Batch"], levels=["Batch", "Continuous"])
    _assign(study, [cell])
    _, captured = _artifact(study, _timeseries_spec(study))

    renamed = _put(
        study.client,
        study.experiment_id,
        "factors",
        {
            "factors": [{"id": cell["factor_id"], "levels": ["Pulse", "Continuous"]}],
        },
    )
    assert renamed.status_code == 200, renamed.text
    _assign(study, [{**cell, "value_categorical": "Pulse"}])

    saved = study.client.get(f"/api/artifact-materializations/{captured['id']}")
    assert saved.status_code == 200, saved.text
    assert saved.json()["freshness"]["data_state"] == "stale"
    assert saved.json()["freshness"]["reasons"] == ["condition_changed"]
    assert saved.json()["payload"]["series"][0]["run_condition"]["label"] == "Feed: Batch"


def test_editing_a_recorded_condition_shadowed_by_a_planned_value_leaves_the_chart_fresh(
    series_study,
):
    study = series_study
    (planned,) = _condition_cells(study, "pH", ["7"])
    recorded = {**planned, "kind": "recorded", "value_numeric": "8", "provenance": "Log"}
    _assign(study, [planned, recorded])
    _, captured = _artifact(study, _timeseries_spec(study))

    _assign(study, [{**recorded, "value_numeric": "9", "reason": "Corrected log entry"}])

    saved = study.client.get(f"/api/artifact-materializations/{captured['id']}")
    assert saved.status_code == 200, saved.text
    assert saved.json()["freshness"]["data_state"] == "fresh"


@pytest.mark.parametrize("series_study", [((1.0, 3.0, 5.0),) * 4], indirect=True)
def test_chart_captures_text_for_assigned_runs_and_omits_it_for_other_runs(series_study):
    study = series_study
    unassigned = _unassign_command(study.client, study.experiment_id, study.run_ids[-1])
    assert unassigned.status_code == 200, unassigned.text
    ph = _condition_cells(study, "pH", ["0.001", "0.0000005"])
    temperatures = _condition_cells(study, "Temperature", ["25", "30"], position=2)
    _assign(study, [*ph, *temperatures])

    _, captured = _artifact(study, _timeseries_spec(study))
    conditions = [series.get("run_condition") for series in captured["payload"]["series"]]
    assert [condition and condition["label"] for condition in conditions] == [
        "Temperature: 25 dimensionless · pH: 0.001 dimensionless",
        "Temperature: 30 dimensionless · pH: 0.0000005 dimensionless",
        None,
        None,
    ]
    assert [condition and condition["order"] for condition in conditions] == [
        [25, 0.001],
        [30, 0.0000005],
        None,
        None,
    ]
    assert all("run_condition" not in series for series in captured["payload"]["series"][2:])
    response = study.client.get(f"/api/experiments/{study.experiment_id}/conditions")
    assert response.status_code == 200, response.text
    assert {row["value_numeric"] for row in response.json()["assignments"]} == {
        "0.0000005",
        "0.001",
        "25",
        "30",
    }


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
    publication_id = _publish_chart(series_study, chart, captured)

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
