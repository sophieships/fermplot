"""Read a mixed study through the existing scalar and evidence endpoints."""

import csv
from io import StringIO

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType, PreviewJob
from tests.analysis_plan_fixtures import study as study
from tests.artifact_fixtures import _created_artifact, _detail, _table_spec
from tests.balance_response_fixtures import balance_spec
from tests.preview_fixtures import _consume_on_first_poll, _rows
from tests.response_fixtures import _versions
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.test_effects_captures_api import _complete

pytestmark = pytest.mark.integration


@pytest.fixture
def mixed(study):
    study.refresh(study.run_ids)
    scalar = _versions(study.client, study.experiment_id)["Peak"]

    def add_balance():
        with Session(study.engine) as db:
            metric_id = db.scalar(
                select(MeasurementType.id).where(MeasurementType.code == "glucose")
            )
        study.write(
            "PUT",
            "/responses",
            {
                "responses": [
                    {
                        "label": "Net formation",
                        "position": 2,
                        "spec": balance_spec("net_formation:v1", concentration=metric_id),
                    }
                ]
            },
        )
        return _versions(study.client, study.experiment_id)["Net formation"]

    return study, scalar, add_balance


def _get(study, path, **params):
    response = study.client.get(study.root + path, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _for_response(items, identity):
    return [item for item in items if item.get("response_id") == identity]


def _assert_matrix(before, after, scalar, balance):
    assert _for_response(after["specs"], scalar) == _for_response(before["specs"], scalar)
    [spec] = _for_response(after["specs"], balance)
    assert spec["spec"]["calculation"]["method"] == "net_formation:v1"
    original = {run["id"]: run["cells"] for run in before["rows"]}
    assert original
    for run in after["rows"]:
        assert _for_response(run["cells"], scalar) == _for_response(original[run["id"]], scalar)
        [blocked] = _for_response(run["cells"], balance)
        assert (blocked["freshness"], blocked["unavailable_reason"], blocked["scalar"]) == (
            "unavailable",
            "method_not_runnable",
            None,
        )
        assert blocked["spec_version_id"] == spec["id"]
        assert blocked["analysis_run_id"] is blocked["refresh"] is None


@pytest.mark.core
def test_matrix_and_definition_list_read_a_balance_alongside_a_current_scalar(mixed):
    study, scalar, add_balance = mixed
    before = _get(study, "/matrix")
    balance = add_balance()
    _assert_matrix(before, _get(study, "/matrix"), scalar["id"], balance["id"])
    assert _get(study, "/responses")["responses"][0] == scalar
    assert balance["active_spec"]["unavailable_reason"] == "method_not_runnable"


def test_summary_counts_balance_values_as_unavailable(mixed):
    study, scalar, add_balance = mixed
    before = _get(study, "/summary")["responses"][0]
    balance = add_balance()
    [current, blocked] = _get(study, "/summary")["responses"]
    assert current == before
    assert current["response"]["id"] == scalar["id"]
    assert blocked["response"]["id"] == balance["id"]
    assert blocked["eligible_count"] == 0 and blocked["members"] == []
    assert blocked["exclusions"]["method_not_runnable"] == len(study.run_ids)


def test_science_query_lists_unavailable_balances_without_a_recompute_command(mixed):
    study, scalar, add_balance = mixed
    query = {
        "kind": "responses",
        "experiment_id": str(study.experiment_id),
        "run_ids": [str(run) for run in study.run_ids],
    }

    def read():
        response = study.client.post("/api/scientific-queries", json=query)
        assert response.status_code == 200, response.text
        return response.json()

    before = read()
    balance = add_balance()
    after = read()
    _assert_matrix(before, after, scalar["id"], balance["id"])
    assert after["recompute"] is None


def test_effects_withholds_the_balance_and_keeps_the_scalar_fit(mixed):
    study, scalar, add_balance = mixed
    before = _get(study, "/effects")["responses"][0]
    assert before["outcome"] == "fitted"
    balance = add_balance()
    [current, blocked] = _get(study, "/effects")["responses"]
    assert current == before and current["response_id"] == scalar["id"]
    assert blocked["response_id"] == balance["id"]
    assert (blocked["outcome"], blocked["withheld"], blocked["fit"]) == (
        "withheld",
        "method_not_runnable",
        None,
    )


def test_export_carries_the_balance_definition_and_unavailable_cells(mixed):
    study, scalar, add_balance = mixed
    before = _get(study, "/export", representation="matrix")["matrix"]
    balance = add_balance()
    after = _get(study, "/export", representation="matrix")["matrix"]
    _assert_matrix(before, after, scalar["id"], balance["id"])
    exported = study.client.get(
        study.root + "/export", params={"representation": "matrix", "format": "csv"}
    )
    assert exported.status_code == 200, exported.text
    assert "method_not_runnable" in {
        row.get("unavailable_reason") for row in csv.DictReader(StringIO(exported.text))
    }


def test_table_evidence_carries_balance_definitions_without_result_edges(mixed, monkeypatch):
    study, scalar, add_balance = mixed
    monkeypatch.setenv("FEATURE_ARTIFACTS_ENABLED", "true")

    def preview():
        response = study.client.post("/api/artifacts/preview", json={"spec": _table_spec(study)})
        assert response.status_code == 200, response.text
        return response.json()

    before = preview()
    balance = add_balance()
    after = preview()
    _assert_matrix(
        before["payload"]["matrix"], after["payload"]["matrix"], scalar["id"], balance["id"]
    )
    head = _detail(study, _created_artifact(study, _table_spec(study)))["head_materialization"]
    saved = study.client.get(f"/api/artifact-materializations/{head['id']}")
    assert saved.status_code == 200, saved.text
    payload = saved.json()
    _assert_matrix(
        before["payload"]["matrix"], payload["payload"]["matrix"], scalar["id"], balance["id"]
    )
    assert _for_response(payload["input_manifest"]["dependencies"], balance["id"]) == []


def test_completion_and_capture_keep_the_scalar_and_record_the_balance_refusal(mixed):
    study, scalar, add_balance = mixed
    effect_before = _get(study, "/effects")["responses"][0]
    before = _complete(study, acknowledge_incomplete=True, reason="Reference missing")[
        "response_manifest"
    ]["matrix"]
    study.write("POST", "/transitions", {"action": "reopen", "reason": "Review balance"})
    balance = add_balance()
    snapshot = _complete(study, acknowledge_incomplete=True, reason="Balance pending execution")
    manifest = snapshot["response_manifest"]
    _assert_matrix(before, manifest["matrix"], scalar["id"], balance["id"])
    [outcome] = _for_response(manifest["effects"], balance["id"])
    assert outcome["capture_id"] is None and outcome["refusal"] == "method_not_runnable"
    [capture] = snapshot["effects_captures"]
    assert _get(study, f"/effects/captures/{capture['id']}")["response"] == effect_before


def test_preview_keeps_scalar_science_and_resolves_balance_inputs_without_a_job(
    mixed, scalar_fixture, monkeypatch
):
    study, scalar, add_balance = mixed
    run = str(study.run_ids[0])

    def preview(spec, runnable):
        if runnable:
            _consume_on_first_poll(monkeypatch, study, scalar_fixture.root)
        reply = study.client.post(
            study.root + "/responses/preview", json={"run_id": run, "spec": spec}
        )
        assert reply.status_code == 200, reply.text
        return reply.json()

    spec = scalar["active_spec"]["spec"]
    before = preview(spec, runnable=True)
    balance = add_balance()["active_spec"]["spec"]
    after = preview(spec, runnable=True)
    assert before["snapshot"]["result"] == after["snapshot"]["result"]
    jobs = _rows(study.engine, PreviewJob)
    prepared = preview(balance, runnable=False)
    assert prepared["snapshot"]["spec"]["calculation"]["method"] == "net_formation:v1"
    assert prepared["snapshot"]["inputs"]["concentration"]["reason"] == "acquisition_none_eligible"
    assert _rows(study.engine, PreviewJob) == jobs


def test_history_keeps_scalar_entries_and_has_no_balance_execution(mixed):
    study, scalar, add_balance = mixed
    run = str(study.run_ids[0])
    before = _get(study, f"/responses/{scalar['id']}/history", run_id=run)
    balance = add_balance()
    assert _get(study, f"/responses/{scalar['id']}/history", run_id=run) == before
    blocked = _get(study, f"/responses/{balance['id']}/history", run_id=run)
    assert blocked["entries"] == [] and blocked["unavailable_reason"] == "method_not_runnable"
