"""A closed confirmation blocks the whole split or batch before any files are queued."""

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import SourceFileBatchFile
from tests.analysis_plan_fixtures import study as study
from tests.response_fixtures import _etag
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.source_file_batch_fixtures import _plan, _readings, _revision
from tests.source_file_split_fixtures import _counts, _plate, _split, _staged
from tests.test_experiment_confirmations import NOISY, _bind, _commit, _draft, _review

pytestmark = pytest.mark.integration


@pytest.fixture
def closed_destination(source_preview_worker, study, monkeypatch, tmp_path):
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    _, body, headers = _review(study, Dose="6")
    unit_id = _commit(study, body, headers)["unit_id"]
    run_id = _draft(study)
    _bind(study, unit_id, run_id)
    study.write("POST", f"/runs/{run_id}/unassign", {"reason": "Withdraw"})
    experiment_id = str(study.experiment_id)
    destination = {"experiment_id": experiment_id, "unit_id": unit_id}
    return destination, {experiment_id: _etag(study.client, experiment_id)}


@pytest.mark.parametrize("study", [NOISY], indirect=True)
def test_split_refuses_a_closed_confirmation_before_queuing_any_series(study, closed_destination):
    destination, etags = closed_destination
    staged_id = _staged(study.client, _plate(["A01", "A02"]))
    rows = [
        {"series": "A01", "new_run_name": "First"},
        {"series": "A02", "destination": destination},
    ]
    before = _counts(study.engine)

    refused = _split(study.client, staged_id, rows, etags=etags)

    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == {
        "code": "source_file_split_invalid",
        "errors": [{"pointer": "/rows/1", "code": "confirmation_already_bound", "series": "A02"}],
        "error_total": 1,
    }
    assert _counts(study.engine) == before
    assert study.client.get(f"/api/source-files/{staged_id}").status_code == 200


@pytest.mark.parametrize("study", [NOISY], indirect=True)
def test_batch_refuses_a_closed_confirmation_before_planning_any_file(study, closed_destination):
    destination, etags = closed_destination
    revision_id = _revision(study.client)
    first = _staged(study.client, _readings(0.1), filename="first.csv")
    second = _staged(study.client, _readings(0.2), filename="second.csv")
    rows = [
        {"source_file_id": first, "new_run_name": "First"},
        {"source_file_id": second, "destination": destination},
    ]
    before = _counts(study.engine)

    refused = _plan(study.client, revision_id, rows, etags=etags)

    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == {
        "code": "source_file_batch_invalid",
        "errors": [
            {"pointer": "/rows/1", "code": "confirmation_already_bound", "source_file_id": second}
        ],
        "error_total": 1,
    }
    assert _counts(study.engine) == before
    with Session(study.engine) as db:
        assert db.scalar(select(SourceFileBatchFile)) is None
    for staged_id in (first, second):
        assert study.client.get(f"/api/source-files/{staged_id}").status_code == 200
