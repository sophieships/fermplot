"""Read analysis choices through saved table and KPI materializations."""

import pytest

from tests.artifact_fixtures import (
    _created_artifact,
    _detail,
    _kpi_spec,
    _table_spec,
    author_response,
    compute_responses,
)
from tests.artifact_fixtures import series_study as series_study
from tests.response_fixtures import _put_responses, _versions
from tests.response_fixtures import resolver_without_choices as resolver_without_choices
from tests.test_artifact_cell_freshness import _refresh

pytestmark = pytest.mark.integration


def _set_window(study, end_hours):
    active = _versions(study.client, study.experiment_id)["Mean"]["active_spec"]
    spec = active["spec"]
    spec["selection"]["window"] = {"kind": "interval", "start_hours": 0, "end_hours": end_hours}
    edited = _put_responses(
        study.client,
        study.experiment_id,
        {"responses": [{"id": str(study.response_id), "spec": spec}]},
    )
    assert edited.status_code == 200, edited.text
    study.spec_version_id = _versions(study.client, study.experiment_id)["Mean"]["active_spec"][
        "id"
    ]


def _head(study, artifact_id):
    return _detail(study, artifact_id)["head_materialization"]


def _windows(evidence):
    return [item for item in evidence["choices"] if item["record"]["key"] == "response_window"]


@pytest.mark.parametrize(
    "series_study", [((1.0, 3.0, 5.0), (2.0, 6.0, 10.0), (3.0, 9.0, 15.0))], indirect=True
)
def test_saved_table_counts_shared_choices_and_marks_only_overridden_values(series_study, tmp_path):
    study = author_response(series_study, tmp_path)
    first, second, default = study.run_ids
    compute_responses(study, tmp_path, [default])
    _set_window(study, 1)
    compute_responses(study, tmp_path, [first, second])

    saved = _head(study, _created_artifact(study, _table_spec(study)))
    evidence = saved["choice_evidence"]
    assert evidence["choices_not_recorded"] == 0
    cells = {row["id"]: row["cells"][0] for row in saved["payload"]["matrix"]["rows"]}
    assert cells[str(default)]["scalar"]["value"] == 9
    assert cells[str(default)]["analysis_result_id"] not in evidence["values"]
    for run_id, value in [(first, 2), (second, 4)]:
        cell = cells[str(run_id)]
        assert cell["scalar"]["value"] == value
        marker = evidence["values"][cell["analysis_result_id"]]
        assert marker["non_default_choices"] == ["response_window"]
        [index] = marker["record_indices"]
        counted = evidence["choices"][index]
        assert counted["record"]["value"] == {"kind": "interval", "start_hours": 0, "end_hours": 1}
        assert counted["record"]["origin"]["kind"] == "person"
        assert counted["value_count"] == 2
    assert {
        item["record"]["origin"]["kind"]: item["value_count"] for item in _windows(evidence)
    } == {
        "default": 1,
        "person": 2,
    }


def test_saved_kpi_reports_choices_of_its_contributors(series_study, tmp_path):
    study = author_response(series_study, tmp_path)
    _set_window(study, 1)
    compute_responses(study, tmp_path, study.run_ids)

    saved = _head(study, _created_artifact(study, _kpi_spec(study, sample_role="control")))
    [contributor] = saved["payload"]["contributors"]
    assert saved["payload"]["value"] == 2
    evidence = saved["choice_evidence"]
    marker = evidence["values"][contributor["analysis_result_id"]]
    assert marker["non_default_choices"] == ["response_window"]
    [window] = _windows(evidence)
    assert window["record"]["origin"]["level"] == "response"
    assert window["value_count"] == 1


@pytest.mark.parametrize("spec", [_table_spec, _kpi_spec])
def test_saved_evidence_counts_legacy_values_without_markers(
    series_study, tmp_path, resolver_without_choices, spec
):
    study = author_response(series_study, tmp_path)
    _set_window(study, 1)
    compute_responses(study, tmp_path, [study.run_ids[0]])

    saved = _head(study, _created_artifact(study, spec(study)))
    resolver_without_choices.undo()
    assert saved["choice_evidence"] == {"choices": [], "values": {}, "choices_not_recorded": 1}


def test_recomputed_choice_marks_artifact_stale_and_refresh_pins_the_new_choice(
    series_study, tmp_path
):
    study = author_response(series_study, tmp_path)
    compute_responses(study, tmp_path, study.run_ids)
    artifact_id = _created_artifact(study, _kpi_spec(study))
    before = _head(study, artifact_id)
    assert before["freshness"]["data_state"] == "fresh"
    assert before["choice_evidence"]["values"] == {}

    _set_window(study, 1)
    compute_responses(study, tmp_path, study.run_ids)
    stale = _head(study, artifact_id)
    assert stale["freshness"]["data_state"] == "stale"
    assert "result_changed" in stale["freshness"]["reasons"]
    assert stale["choice_evidence"] == before["choice_evidence"]

    _refresh(study, artifact_id)
    after = _head(study, artifact_id)
    assert after["freshness"]["data_state"] == "fresh"
    assert after["payload"]["value"] == 3
    [window] = _windows(after["choice_evidence"])
    assert window["record"]["value"] == {"kind": "interval", "start_hours": 0, "end_hours": 1}
    assert window["value_count"] == 2

    historical = study.client.get(f"/api/artifact-materializations/{before['id']}")
    assert historical.status_code == 200, historical.text
    assert historical.json()["choice_evidence"] == before["choice_evidence"]
    assert historical.json()["payload_hash"] == before["payload_hash"]
