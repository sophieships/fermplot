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
            "uncomputed",
            None,
            None,
        )
        assert blocked["analysis_run_id"] is None


def test_every_reader_keeps_the_scalar_and_shows_the_balance_as_uncomputed(mixed, monkeypatch):
    study, scalar, add_balance = mixed
    monkeypatch.setenv("FEATURE_ARTIFACTS_ENABLED", "true")
    runs = [str(run) for run in study.run_ids]
    query = {"kind": "responses", "experiment_id": str(study.experiment_id), "run_ids": runs}

    def post(path, body):
        response = study.client.post(path, json=body)
        assert response.status_code == 200, response.text
        return response.json()

    def read():
        return {
            "matrix": _get(study, "/matrix"),
            "export": _get(study, "/export", representation="matrix")["matrix"],
            "query": post("/api/scientific-queries", query),
            "artifact": post("/api/artifacts/preview", {"spec": _table_spec(study)})["payload"][
                "matrix"
            ],
            "summary": _get(study, "/summary")["responses"],
            "effects": _get(study, "/effects")["responses"],
            "history": _get(study, f"/responses/{scalar['id']}/history", run_id=runs[0]),
        }

    before = read()
    assert before["effects"][0]["outcome"] == "fitted"
    balance = add_balance()
    after = read()

    for surface in ("matrix", "export", "query", "artifact"):
        _assert_matrix(before[surface], after[surface], scalar["id"], balance["id"])
    assert after["query"]["recompute"]["spec_version_ids"] == [balance["active_spec"]["id"]]
    assert _get(study, "/responses")["responses"][0] == scalar

    [summary, uncomputed] = after["summary"]
    assert [summary] == before["summary"] and summary["response"]["id"] == scalar["id"]
    assert uncomputed["response"]["id"] == balance["id"]
    assert uncomputed["eligible_count"] == 0 and uncomputed["members"] == []
    assert uncomputed["exclusions"]["uncomputed"] == len(runs)

    [fitted, withheld] = after["effects"]
    assert [fitted] == before["effects"] and withheld["response_id"] == balance["id"]
    assert (withheld["outcome"], withheld["withheld"], withheld["fit"]) == (
        "withheld",
        "responses_not_current",
        None,
    )

    assert after["history"] == before["history"]
    empty = _get(study, f"/responses/{balance['id']}/history", run_id=runs[0])
    assert empty["entries"] == [] and empty["total"] == 0

    exported = study.client.get(
        study.root + "/export", params={"representation": "matrix", "format": "csv"}
    )
    assert exported.status_code == 200, exported.text
    assert "uncomputed" in {row["freshness"] for row in csv.DictReader(StringIO(exported.text))}

    head = _detail(study, _created_artifact(study, _table_spec(study)))["head_materialization"]
    assert _for_response(head["input_manifest"]["dependencies"], balance["id"]) == []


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
    assert outcome["capture_id"] is None and outcome["refusal"] == "responses_not_current"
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
