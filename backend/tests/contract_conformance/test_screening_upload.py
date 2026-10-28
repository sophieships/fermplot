"""Golden-contract coverage for screening imports and file uploads."""

from pathlib import Path
from uuid import uuid4

import pytest
from hypothesis import given

from tests.contract_conformance._harness import (
    authorized_headers,
    cases,
    check_case,
    operations,
    registered,
    settings,
)
from tests.screening_fixtures import _commit, _culture_csv, _mapping, _preview, _publish, _study
from tests.upload_fixtures import PLAIN_CSV, _upload_capacity

pytestmark = pytest.mark.integration
OPERATIONS = operations(tag="screening") + operations(tag="upload")


@pytest.fixture
def upload_environment(series_study, authed_client, monkeypatch, tmp_path):
    """Configure retained storage through the shared upload capacity helper."""
    import magic

    import app.api.endpoints.upload as upload
    import app.services.upload_storage as upload_storage

    assert magic.from_buffer(b"plate_key,well,sample_code,od\nP1,A01,S-0,0.1\n", mime=True)
    monkeypatch.setenv("FEATURE_SCREENING_ENABLED", "true")
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    monkeypatch.setattr(upload_storage, "DEFAULT_UPLOAD_STORAGE_DIR", tmp_path)
    monkeypatch.setattr(upload, "UPLOAD_STORAGE_DIR", tmp_path)
    _upload_capacity(series_study.engine, tmp_path)
    return authed_client(series_study)


@pytest.fixture
def screening_world(series_study, upload_environment):
    """Retain independent previewed and published plate imports."""
    client = upload_environment
    experiment_id = _study(series_study.engine, placements=["P1/A01"])
    preview = _preview(
        client, experiment_id, _culture_csv(["A01"]), _mapping(series_study.catalogue)
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["batch_id"] is not None, body
    published_experiment_id = _study(series_study.engine, placements=["P1/A01"])
    published_preview = _preview(
        client, published_experiment_id, _culture_csv(["A01"]), _mapping(series_study.catalogue)
    )
    assert published_preview.status_code == 200, published_preview.text
    published_body = published_preview.json()
    accepted = _commit(client, published_body, key=str(uuid4()))
    assert accepted.status_code == 202, accepted.text
    outcome = _publish(series_study.engine)
    assert outcome.state == "published", outcome
    return client, experiment_id, body, published_body


@pytest.fixture
def uploaded_sources(upload_environment, ambr_station_zip, write_csv):
    """Upload real CSV and station ZIP sources independently of screening."""
    client = upload_environment
    csv_path = write_csv(PLAIN_CSV.decode())
    for path, kind, media in (
        (Path(csv_path), "timeseries", "text/csv"),
        (ambr_station_zip(), "ambr250_station", "application/zip"),
    ):
        response = client.post(
            "/api/upload",
            files={"file": (path.name, path.read_bytes(), media)},
            data={"file_kind": kind, "timezone": "UTC"},
        )
        assert response.status_code == 202, response.text
    return client


@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS])
def test_screening_upload(operation, series_study, upload_environment, ids, request):
    client = upload_environment
    identifiers = ids(series_study)
    if "screening" in operation.definition.raw.get("tags", []):
        client, experiment_id, preview, published = request.getfixturevalue("screening_world")
        batch = published if operation.path.endswith("/result") else preview
        identifiers = ids(series_study, experiment_id=experiment_id, batch_id=batch["batch_id"])
    elif operation.path == "/api/upload":
        client = request.getfixturevalue("uploaded_sources")
    headers = authorized_headers(series_study.actor)

    def prepare(case, client):
        case.headers = {**(case.headers or {}), "Idempotency-Key": str(uuid4())}

    @settings
    @given(case=cases(operation, identifiers, headers=headers))
    def valid(case):
        check_case(case, client, prepare=prepare)

    @settings
    @given(case=cases(operation, identifiers, missing=True, headers=headers))
    def missing(case):
        check_case(case, client, prepare=prepare)

    @settings
    @given(case=cases(operation, identifiers, invalid_body=True, headers=headers))
    def invalid(case):
        check_case(case, client, invalid_body=True, prepare=prepare)

    valid()
    if operation.path_parameters:
        missing()
    if any(body.is_negatable for body in operation.body):
        invalid()
