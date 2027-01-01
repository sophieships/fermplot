import io
import json
import zipfile
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    AnalysisRun,
    MeasurementChannel,
    ResponseJob,
    Run,
    ScientificInputManifest,
)
from app.workers.response_control import QUANTITY_KIND
from tests.response_fixtures import (
    _put_responses,
    _recompute,
    _spec,
    _versions,
    claim_response,
    publish_next_response,
    run_claimed,
)
from tests.response_fixtures import responses as responses
from tests.response_fixtures import retained_study as retained_study
from tests.unit_resolution_support import seen_channel

pytestmark = pytest.mark.integration


def _declare(study):
    path = f"/api/runs/{study.run_id}/quantities"
    spec = _spec(study.catalogue, "sample_mean:v1")
    preview = study.client.post(path + "/preview", json=spec)
    assert preview.status_code == 200, preview.text
    body = {"action": "declare", "name": "Mean", "spec": spec, "review": preview.json()["review"]}
    response = study.client.post(path, json=body, headers={"Idempotency-Key": str(uuid4())})
    assert response.status_code == 200, response.text
    return path


def test_same_retained_result_on_run_and_experiment(
    retained_study, monkeypatch, api_client, principal_factory
):
    study = retained_study
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(study.root))
    response = publish_next_response(study)
    path = _declare(study)
    claim = claim_response(study.engine, QUANTITY_KIND)
    assert run_claimed(claim, database_url=study.database_url, storage_root=study.root) is None
    (result,) = study.client.get(path).json()
    cell = study.client.get(f"/api/experiments/{study.experiment_id}/matrix").json()["rows"][0][
        "cells"
    ][0]
    assert result["published"]["value"]["result"]["value"] == cell["scalar"]["value"] == 2
    assert result["published"]["stale_reasons"] == []
    with Session(study.engine) as db:
        job = db.get_one(ResponseJob, response.job_id)
        analysis = db.get_one(AnalysisRun, job.analysis_run_id)
        experiment = db.get_one(ScientificInputManifest, analysis.input_manifest_id)
        run = db.get_one(ScientificInputManifest, UUID(result["published"]["manifest_id"]))
        expected = {c["key"]: c for c in experiment.context["choices"]}
        evidence = {c["key"]: c for c in run.context["choices"]}
        assert evidence["result_method_and_version"] == expected["result_method_and_version"]
        assert evidence["raw_reading_immutable"] == expected["raw_reading_immutable"]
        assert {k: v["value"] for k, v in evidence.items()} == {
            k: v["value"] for k, v in expected.items()
        }
    page = study.client.get(
        path + "/readings", params={"analysis_id": result["published"]["analysis_run_id"]}
    )
    assert page.status_code == 200, page.text
    assert [item["value"] for item in page.json()["readings"]] == [1, 3, 8, None]
    assert page.json()["plots"][0]["points"] == [[0, 1], [1, 3]]
    bundle = study.client.get(f"/api/runs/{study.run_id}/export?include=metadata")
    assert bundle.status_code == 200, bundle.text
    with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
        (exported,) = json.loads(archive.read("run.json"))["quantities"]
    assert exported["published"]["analysis_result_id"] == result["published"]["analysis_result_id"]
    assert exported["published"]["value"]["result"]["value"] == 2
    admin = principal_factory("admin", id=DEVELOPER_USER_ID, workspace_id=DEVELOPMENT_SANDBOX_ID)
    workspace = api_client(authorization=admin).get("/api/workspace-export")
    assert workspace.status_code == 200, workspace.text
    with zipfile.ZipFile(io.BytesIO(workspace.content)) as archive:
        document = json.loads(archive.read(f"runs/{study.run_id}/run.json"))
    assert document["quantities"] == [exported]


def test_same_spec_needs_a_new_review_after_the_run_changes(retained_study, monkeypatch):
    study = retained_study
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(study.root))
    path = f"/api/runs/{study.run_id}/quantities"
    spec = _spec(study.catalogue, "sample_mean:v1")
    review = study.client.post(path + "/preview", json=spec).json()["review"]
    with Session(study.engine) as db, db.begin():
        db.get_one(Run, study.run_id).data_revision += 1
    response = study.client.post(
        path,
        json={"action": "declare", "name": "Mean", "spec": spec, "review": review},
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "quantity_review_changed"
    assert study.client.get(path).json() == []


def test_removed_declaration_fences_a_claim(retained_study, monkeypatch):
    study = retained_study
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(study.root))
    path = _declare(study)
    claim = claim_response(study.engine, QUANTITY_KIND)
    response = study.client.post(
        path,
        json={"action": "remove", "current_job_id": str(claim.job_id), "change_reason": "cleanup"},
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert response.status_code == 200, response.text
    refusal = run_claimed(claim, database_url=study.database_url, storage_root=study.root)
    assert refusal is not None and refusal.code == "spec_version_stale"
    assert study.client.get(path).json() == []


def test_edit_requires_its_own_review_and_keeps_the_previous_result(retained_study, monkeypatch):
    study = retained_study
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(study.root))
    path = _declare(study)
    claim = claim_response(study.engine, QUANTITY_KIND)
    assert run_claimed(claim, database_url=study.database_url, storage_root=study.root) is None
    (before,) = study.client.get(path).json()
    edit = {
        "action": "edit",
        "name": "Maximum",
        "current_job_id": before["job_id"],
        "spec": _spec(study.catalogue, "max:v1"),
        "review": study.client.post(path + "/preview", json=before["spec"]).json()["review"],
        "change_reason": "cleanup",
    }
    refused = study.client.post(path, json=edit, headers={"Idempotency-Key": str(uuid4())})
    assert refused.status_code == 409, refused.text
    edit["review"] = study.client.post(path + "/preview", json=edit["spec"]).json()["review"]
    saved = study.client.post(path, json=edit, headers={"Idempotency-Key": str(uuid4())})
    assert saved.status_code == 200, saved.text
    (pending,) = study.client.get(path).json()
    assert pending["id"] == before["id"]
    assert pending["published"]["value"]["result"]["value"] == 2
    assert pending["published"]["stale_reasons"] == ["spec_changed", "method_changed"]
    claim = claim_response(study.engine, QUANTITY_KIND)
    assert run_claimed(claim, database_url=study.database_url, storage_root=study.root) is None
    (after,) = study.client.get(path).json()
    assert after["published"]["value"]["result"]["value"] == 3
    assert after["published"]["stale_reasons"] == []


def test_calculated_number_retains_both_inputs(retained_study, monkeypatch):
    study = retained_study
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(study.root))
    publish_next_response(study)
    path = f"/api/runs/{study.run_id}/quantities"
    spec = _spec(study.catalogue, "max:v1")
    unit = spec["output"]["unit_id"]
    spec["formula"] = {
        "left_name": "Peak",
        "operation": "difference:v1",
        "input_unit_id": unit,
        "right": {
            "name": "Mean",
            "method": "sample_mean:v1",
            "input": spec["input"],
            "window": {"kind": "all"},
            "quality": ["good"],
            "unit_id": unit,
        },
    }
    ratio_in_grams = {**spec, "formula": {**spec["formula"], "operation": "ratio:v1"}}
    refused = study.client.post(path + "/preview", json=ratio_in_grams)
    assert refused.json()["value"]["result"]["reason"] == "output_unit_incompatible"
    preview = study.client.post(path + "/preview", json=spec)
    assert preview.status_code == 200, preview.text
    result = preview.json()["value"]["result"]
    assert result["value"] == 1
    assert [r["hours"] for r in result["calculated"]["left"] if not r["reason"]] == [1]
    assert [row["reason"] for row in result["calculated"]["right"]] == [
        None,
        None,
        "quality_excluded",
        "missing_value",
    ]
    body = {"action": "declare", "name": "Excess", "spec": spec, "review": preview.json()["review"]}
    response = study.client.post(path, json=body, headers={"Idempotency-Key": str(uuid4())})
    assert response.status_code == 200, response.text
    claim = claim_response(study.engine, QUANTITY_KIND)
    assert run_claimed(claim, database_url=study.database_url, storage_root=study.root) is None
    (row,) = study.client.get(path).json()
    assert row["published"]["value"]["result"] == result
    assert not row["published"]["stale_reasons"]
    written = _put_responses(
        study.client,
        study.experiment_id,
        {
            "responses": [
                {
                    "id": study.response_id,
                    "label": "Excess",
                    "position": 1,
                    "is_primary": True,
                    "spec": spec,
                }
            ]
        },
    )
    assert written.status_code == 200, written.text
    version = _versions(study.client, study.experiment_id)["Excess"]["active_spec"]["id"]
    admitted = _recompute(
        study.client,
        study.experiment_id,
        {"run_ids": [str(study.run_id)], "spec_version_ids": [version]},
    )
    assert admitted.status_code == 202, admitted.text
    publish_next_response(study)
    cell = study.client.get(f"/api/experiments/{study.experiment_id}/matrix").json()["rows"][0][
        "cells"
    ][0]
    assert cell["scalar"]["value"] == result["value"]
    compact = cell["scalar"]["calculated"]
    assert not compact["left"] and not compact["right"] and compact["omitted"] == 8
    history = study.client.get(
        f"/api/experiments/{study.experiment_id}/responses/{study.response_id}/history",
        params={"run_id": str(study.run_id)},
    )
    assert history.status_code == 200, history.text
    assert history.json()["entries"][0]["science"]["scalar"]["calculated"] == result["calculated"]


@pytest.mark.parametrize(
    ("operation", "options", "expected"),
    [
        ("linear:v1", dict(factor=2, factor_unit="1", intercept=1), 7),
        ("series_difference:v1", {}, 0),
    ],
)
def test_calculated_series_preview(retained_study, monkeypatch, operation, options, expected):
    study = retained_study
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(study.root))
    spec = _spec(study.catalogue)
    unit = spec["output"]["unit_id"]
    if not options:
        options = {
            "right": {
                "name": "Partner",
                "method": "last:v1",
                "unit_id": unit,
                "input": spec["input"],
                "quality": ["good"],
                "window": {"kind": "all"},
            }
        }
    spec["formula"] = {
        "operation": operation,
        "left_name": "Titer",
        "input_unit_id": unit,
        **options,
    }
    preview = study.client.post(f"/api/runs/{study.run_id}/quantities/preview", json=spec)
    assert preview.status_code == 200, preview.text
    result = preview.json()["value"]["result"]
    assert result["value"] == expected
    assert [row["hours"] for row in result["calculated"]["series"]] == [0, 1]


def test_calibration_recomputes_from_a_corrected_source(retained_study, monkeypatch):
    study = retained_study
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(study.root))
    path = f"/api/runs/{study.run_id}/quantities"
    spec = _spec(study.catalogue)
    spec["formula"] = {
        "operation": "linear:v1",
        "left_name": "Product",
        "input_unit_id": spec["output"]["unit_id"],
        "factor": 2,
        "factor_unit": "1",
        "intercept": 1,
    }
    preview = study.client.post(path + "/preview", json=spec).json()

    def publish(command):
        response = study.client.post(path, json=command, headers={"Idempotency-Key": str(uuid4())})
        assert response.status_code == 200, response.text
        claim = claim_response(study.engine, QUANTITY_KIND)
        assert run_claimed(claim, database_url=study.database_url, storage_root=study.root) is None
        return study.client.get(path).json()[0]

    row = publish(
        {"action": "declare", "name": "Dilution", "spec": spec, "review": preview["review"]}
    )
    bundle = study.client.get(f"/api/runs/{study.run_id}/export?include=metadata")
    with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
        (exported,) = json.loads(archive.read("run.json"))["quantities"]
    assert (
        exported["published"]["value"]["result"]["calculated"]
        == preview["value"]["result"]["calculated"]
    )
    with Session(study.engine) as db:
        channel = db.scalars(select(MeasurementChannel).filter_by(run_id=study.run_id)).one()
        point = dict(
            data_source_id=str(channel.data_source_id),
            column_name=channel.column_name,
            row_index=channel.row_index[1],
        )
    changed = study.client.post(
        "/api/curation/measurements/edit-value",
        json={
            "point": point,
            **seen_channel(channel.data_source_id, channel.column_name),
            "reason": "Correct transcription",
            "value_numeric": 5,
            "change_reason": "correction",
        },
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert changed.status_code == 200, changed.text
    assert "run_changed" in study.client.get(path).json()[0]["published"]["stale_reasons"]
    fresh = publish({"action": "recompute", "current_job_id": row["job_id"]})
    assert fresh["published"]["value"]["result"]["value"] == 11
    assert fresh["published"]["stale_reasons"] == []


@pytest.mark.parametrize(
    ("operation", "options", "symbol", "expected"),
    [
        ("two_point_rate:v1", {}, "g/L/h", 2),
        ("change_difference:v1", {}, "g/L", 0),
        ("first_reach:v1", dict(threshold=2, comparison="above"), "h", 1),
        ("area:v1", dict(gap_hours=1), "g·h/L", 2),
    ],
)
@pytest.mark.parametrize("retained_study", [("product_concentration", "g/L")], indirect=True)
def test_native_time_calculation_preview(
    retained_study, monkeypatch, operation, options, symbol, expected
):
    study = retained_study
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(study.root))
    path = f"/api/runs/{study.run_id}/quantities"
    spec = _spec(study.catalogue)
    spec["selection"] = {"window": {"kind": "interval", "start_hours": 0, "end_hours": 1}}
    spec["formula"] = {
        "operation": operation,
        "left_name": "Product",
        "input_unit_id": spec["output"]["unit_id"],
        **options,
    }
    if operation == "change_difference:v1":
        spec["formula"]["right"] = {
            "name": "Other counter",
            "input": spec["input"],
            "window": spec["selection"]["window"],
            "quality": ["good"],
            "method": "max:v1",
            "unit_id": spec["output"]["unit_id"],
        }
    units = study.client.get(path + "/inputs").json()["calculation_units"]
    spec["output"]["unit_id"] = units[symbol]
    response = study.client.post(path + "/preview", json=spec)
    assert response.status_code == 200, response.text
    result = response.json()["value"]
    assert (result["result"]["value"], result["unit"]) == (expected, symbol)
    if operation == "change_difference:v1":
        spec["selection"]["window"]["end_hours"] = 2
        preview = study.client.post(path + "/preview", json=spec).json()["value"]["result"]
        assert preview["reason"] == "endpoint_missing"
        for side in ("left", "right"):
            assert [r["hours"] for r in preview["calculated"][side]] == [0, 2]
