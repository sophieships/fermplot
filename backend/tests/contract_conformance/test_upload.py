"""Golden-contract coverage for file uploads."""

from pathlib import Path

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
from tests.upload_fixtures import PLAIN_CSV, _plain_upload, _upload_capacity
from tests.unit_resolution_support import keyed

pytestmark = pytest.mark.integration
OPERATIONS = operations(tag="upload")


@pytest.fixture
def upload_environment(series_study, authed_client, monkeypatch, tmp_path):
    """Configure retained storage through the shared upload capacity helper."""
    import app.api.endpoints.upload as upload
    import app.services.upload_storage as upload_storage

    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    monkeypatch.setattr(upload_storage, "DEFAULT_UPLOAD_STORAGE_DIR", tmp_path)
    monkeypatch.setattr(upload, "UPLOAD_STORAGE_DIR", tmp_path)
    _upload_capacity(series_study.engine, tmp_path)
    return authed_client(series_study)


@pytest.fixture
def uploaded_sources(upload_environment, ambr_station_zip, write_csv):
    """Upload real CSV and station ZIP sources."""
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
def test_upload(operation, series_study, upload_environment, ids, request):
    client = upload_environment
    identifiers = ids(series_study)
    if operation.path == "/api/upload":
        client = request.getfixturevalue("uploaded_sources")
    headers = authorized_headers(series_study.actor)

    def known_status(case, response):
        if response.status_code not in (400, 404, 409):
            return False
        detail = response.json().get("detail")
        if operation.path == "/api/upload/file-kind":
            return (case.media_type == "multipart/form-data" and body_is_invalid(case)
                    and response.status_code == 400 and detail == "There was an error parsing the body")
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
        codes = ({"invalid_upload_destination", "ambr_options_invalid", "ambr_timezone_required"}
                 if operation.path == "/api/upload" else set())
        if detail.get("code") not in codes or not isinstance(case.body, dict):
            return False
        code = detail["code"]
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


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: malformed multipart; #1561")
def test_pin_file_kind_malformed_multipart(upload_environment, series_study):
    operation = next(op for op in OPERATIONS if op.path == "/api/upload/file-kind")
    check_case(operation.Case(
        headers=keyed(authorized_headers(series_study.actor)),
        body=[], media_type="multipart/form-data"), upload_environment, invalid_body=True)
