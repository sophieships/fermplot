import io
import json
import zipfile
from uuid import uuid4

import pytest

from app.workers.response_control import QUANTITY_KIND
from tests.response_fixtures import _spec, claim_response, publish_next_response, run_claimed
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
