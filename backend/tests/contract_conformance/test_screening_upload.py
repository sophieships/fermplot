"""Golden-contract coverage for screening imports and file uploads."""

from pathlib import Path
from uuid import uuid4

import pytest
from hypothesis import given

from tests.contract_conformance._harness import (
    authorized_headers,
    body_is_invalid,
    cases,
    check_case,
    operations,
    registered,
    settings,
)
from tests.screening_fixtures import _commit, _culture_csv, _mapping, _preview, _publish, _study
from tests.upload_fixtures import PLAIN_CSV, _plain_upload, _upload_capacity
from tests.unit_resolution_support import keyed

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
        response = (
            _plain_upload(client, content=path.read_bytes(), filename=path.name)
            if kind == "timeseries" else client.post(
                "/api/upload", headers=keyed({}),
                files={"file": (path.name, path.read_bytes(), media)},
                data={"file_kind": kind, "timezone": "UTC"},
            )
        )
        assert response.status_code == 202, response.text
    return client


@pytest.mark.conformance_sweep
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

    missing_batches = {identifiers.get("batch_id", (None, None))[1]}

    def known_status(case, response):
        if response.status_code not in (400, 404, 409):
            return False
        detail = response.json().get("detail")
        if response.status_code == 404:
            if operation.path.endswith("/imports/preview"):
                return ((case.path_parameters or {}).get("experiment_id") == identifiers["experiment_id"][1]
                        and detail == {"code": "not_found"})
            return (case.path_parameters or {}).get("batch_id") in missing_batches and detail == {"code": "not_found"}
        if operation.path in {"/api/upload/file-kind", "/api/experiments/{experiment_id}/imports/preview"}:
            return (case.media_type == "multipart/form-data" and body_is_invalid(case)
                    and response.status_code == 400 and detail == "There was an error parsing the body")
        if operation.path.endswith("/commit"):
            if isinstance(case.body, bytes):
                return (case.media_type == "application/json" and response.status_code == 400
                        and detail == "There was an error parsing the body")
            return (response.status_code == 409 and detail == {"code": "manifest_digest_mismatch"}
                    and isinstance(case.body, dict)
                    and case.body.get("manifest_digest") != preview["manifest_digest"])
        return (operation.path == "/api/upload" and response.status_code == 400
                and detail == "Only CSV files are supported" and isinstance(case.body, dict)
                and case.body.get("file_kind", "timeseries") != "ambr250_station"
                and "file" in case.body)

    def known_body(case, response):
        if response.status_code != 422:
            return False
        detail = response.json().get("detail")
        if not isinstance(detail, dict):
            return False
        codes = ({"invalid_screening_mapping"} if operation.path.endswith("/imports/preview")
                 else {"invalid_upload_destination", "ambr_options_invalid", "ambr_timezone_required"}
                 if operation.path == "/api/upload" else set())
        if detail.get("code") not in codes or not isinstance(case.body, dict):
            return False
        code = detail["code"]
        if code == "invalid_screening_mapping":
            return "mapping" in case.body
        if code == "invalid_upload_destination":
            return "destination" in case.body
        if code == "ambr_timezone_required":
            return case.body.get("file_kind") == "ambr250_station" and not case.body.get("timezone")
        return "ambr_options" in case.body

    known = (("undeclared-status", known_status), ("body-schema", known_body))

    def prepare(case, client):
        case.headers = keyed(case.headers or {})

    @settings
    @given(case=cases(operation, identifiers, headers=headers))
    def valid(case):
        check_case(case, client, known=known, prepare=prepare)

    @settings
    @given(case=cases(operation, identifiers, missing=True, headers=headers))
    def missing(case):
        check_case(case, client, known=known, prepare=prepare)

    @settings
    @given(case=cases(operation, identifiers, invalid_body=True, headers=headers))
    def invalid(case):
        check_case(case, client, invalid_body=True, known=known, prepare=prepare)

    valid()
    if operation.path_parameters:
        missing()
    if any(body.is_negatable for body in operation.body):
        invalid()


@pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: mapping refusal; #1677")
def test_pin_screening_mapping(screening_world):
    client, experiment_id, _, _ = screening_world
    operation = next(op for op in OPERATIONS if op.path.endswith("/imports/preview"))
    check_case(operation.Case(path_parameters={"experiment_id": str(experiment_id)},
                             body={"file": b"", "mapping": "0"},
                             media_type="multipart/form-data"), client)


@pytest.mark.parametrize("suffix", [
    pytest.param("", id="get"),
    pytest.param("/result", id="result"),
    pytest.param("/commit", id="commit"),
])
@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: missing batch; #1678")
def test_pin_screening_missing_batch(upload_environment, suffix):
    operation = next(op for op in OPERATIONS if op.path == f"/api/imports/{{batch_id}}{suffix}")
    kwargs = {"path_parameters": {"batch_id": str(uuid4())}}
    if suffix == "/commit":
        kwargs.update(body={"expected_context_revision": "0", "expected_record_revision": "0",
                            "manifest_digest": "0" * 64, "mode": "sample_assay:v1"},
                      media_type="application/json", headers={"Idempotency-Key": str(uuid4())})
    check_case(operation.Case(**kwargs), upload_environment)


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: manifest mismatch; #1679")
def test_pin_screening_manifest(screening_world):
    client, _, preview, _ = screening_world
    operation = next(op for op in OPERATIONS if op.path.endswith("/commit"))
    check_case(operation.Case(
        path_parameters={"batch_id": preview["batch_id"]},
        headers={"Idempotency-Key": str(uuid4())}, media_type="application/json",
        body={"expected_context_revision": "0", "expected_record_revision": "0",
              "manifest_digest": "0" * 64, "mode": "sample_assay:v1"}), client)


@pytest.mark.parametrize("body", [
    pytest.param({"file": b""}, id="extension", marks=pytest.mark.xfail(
        strict=True, reason="contract-conformance undeclared-status: upload extension; #1680")),
    pytest.param({"file": b"", "destination": "0"}, id="destination", marks=pytest.mark.xfail(
        strict=True, reason="contract-conformance body-schema: upload destination; #1681")),
    pytest.param({"file": b"", "ambr_options": "0"}, id="ambr-options-timeseries", marks=pytest.mark.xfail(
        strict=True, reason="contract-conformance body-schema: AMBR options on timeseries; #1681")),
    pytest.param({"file": b"", "file_kind": "ambr250_station"}, id="ambr-timezone", marks=pytest.mark.xfail(
        strict=True, reason="contract-conformance body-schema: AMBR timezone; #1681")),
    pytest.param({"file": b"", "file_kind": "ambr250_station", "ambr_options": "0"},
                 id="ambr-options-station", marks=pytest.mark.xfail(
                     strict=True, reason="contract-conformance body-schema: AMBR station options; #1681")),
])
def test_pin_upload_refusals(upload_environment, body):
    operation = next(op for op in OPERATIONS if op.path == "/api/upload")
    check_case(operation.Case(body=body, media_type="multipart/form-data", headers=keyed({})), upload_environment)


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: malformed JSON; #1561")
def test_pin_screening_malformed_json(screening_world):
    client, _, preview, _ = screening_world
    operation = next(op for op in OPERATIONS if op.path.endswith("/commit"))
    check_case(operation.Case(
        path_parameters={"batch_id": preview["batch_id"]},
        headers=keyed({}), media_type="application/json", body=b"\x8e"), client,
        invalid_body=True)


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: missing experiment; #1573")
def test_pin_screening_missing_experiment(upload_environment, series_study):
    operation = next(op for op in OPERATIONS if op.path.endswith("/imports/preview"))
    check_case(operation.Case(
        path_parameters={"experiment_id": str(uuid4())},
        headers=keyed(authorized_headers(series_study.actor)),
        body={"file": "", "mapping": ""}, media_type="multipart/form-data"), upload_environment)


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: malformed multipart; #1561")
def test_pin_file_kind_malformed_multipart(upload_environment, series_study):
    operation = next(op for op in OPERATIONS if op.path == "/api/upload/file-kind")
    check_case(operation.Case(
        headers=keyed(authorized_headers(series_study.actor)),
        body=[], media_type="multipart/form-data"), upload_environment, invalid_body=True)


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: malformed preview multipart; #1561")
def test_pin_screening_malformed_multipart(screening_world, series_study):
    client, experiment_id, _, _ = screening_world
    operation = next(op for op in OPERATIONS if op.path.endswith("/imports/preview"))
    check_case(operation.Case(
        path_parameters={"experiment_id": str(experiment_id)},
        headers=keyed(authorized_headers(series_study.actor)),
        body=[], media_type="multipart/form-data"), client, invalid_body=True)
