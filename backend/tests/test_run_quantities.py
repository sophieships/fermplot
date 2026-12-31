import io
import json
import zipfile
from uuid import uuid4

import pytest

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


def test_same_retained_result_on_run_and_experiment(retained_study, monkeypatch):
    study = retained_study
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(study.root))
    publish_next_response(study)
    path = _declare(study)
    claim = claim_response(study.engine, QUANTITY_KIND)
    assert run_claimed(claim, database_url=study.database_url, storage_root=study.root) is None
    (result,) = study.client.get(path).json()
    cell = study.client.get(f"/api/experiments/{study.experiment_id}/matrix").json()["rows"][0][
        "cells"
    ][0]
    assert result["published"]["value"]["result"]["value"] == cell["scalar"]["value"] == 2
    assert result["published"]["stale_reasons"] == []
    bundle = study.client.get(f"/api/runs/{study.run_id}/export?include=metadata")
    assert bundle.status_code == 200, bundle.text
    with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
        (exported,) = json.loads(archive.read("run.json"))["quantities"]
    assert exported["published"]["analysis_result_id"] == result["published"]["analysis_result_id"]
    assert exported["published"]["value"]["result"]["value"] == 2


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
