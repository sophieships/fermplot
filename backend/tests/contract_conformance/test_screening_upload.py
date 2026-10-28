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

pytestmark = pytest.mark.integration
OPERATIONS = operations(tag="screening") + operations(tag="upload")


@pytest.fixture
def screening_world(series_study, authed_client, monkeypatch, tmp_path, ambr_station_zip, write_csv):
    """Retain a real plate preview and upload both supported source containers."""
    import magic

    import app.api.endpoints.upload as upload
    import app.services.upload_storage as upload_storage

    assert magic.from_buffer(b"plate_key,well,sample_code,od\nP1,A01,S-0,0.1\n", mime=True)
    monkeypatch.setenv("FEATURE_SCREENING_ENABLED", "true")
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    monkeypatch.setattr(upload_storage, "DEFAULT_UPLOAD_STORAGE_DIR", tmp_path)
    monkeypatch.setattr(upload, "UPLOAD_STORAGE_DIR", tmp_path)
    client = authed_client(series_study)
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
    csv_path = write_csv("timestamp,temperature\n2026-01-01T00:00:00Z,25\n")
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
    return client, experiment_id, body, published_body


@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS])
def test_screening_upload(operation, series_study, screening_world, ids):
    client, experiment_id, preview, published = screening_world
    batch = published if operation.path.endswith("/result") else preview
    identifiers = ids(series_study, experiment_id=experiment_id, batch_id=batch["batch_id"])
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
