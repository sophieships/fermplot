"""Golden-contract coverage for file uploads."""

from pathlib import Path
from uuid import uuid4

import pytest
from hypothesis import given

from app.api.endpoints import upload as upload_endpoint
from app.schemas.source_files import PREVIEW_BODY_BYTES
from app.services import source_file_preview
from tests.contract_conformance._harness import (
    authorized_headers,
    body_is_invalid,
    cases,
    check_case,
    operations,
    registered,
    settings,
)
from tests.layout_profile_fixtures import CONTROLLER_GERMAN
from tests.upload_fixtures import PLAIN_CSV, _plain_upload, _profile, _propose, _upload_capacity
from tests.unit_resolution_support import keyed

pytestmark = pytest.mark.integration
OPERATIONS = operations(tag="upload")


def _staged_source(client):
    response = client.post(
        "/api/source-files", headers=keyed({}), files={"file": ("staged.csv", PLAIN_CSV, "text/csv")}
    )
    assert response.status_code == 201, response.text
    return response.json()["result"]["id"]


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
    staged = _staged_source(client)
    profiled = {}
    if operation.path.startswith("/api/source-profiles"):
        created = _propose(client, {}, staged)
        assert created.status_code == 201, created.text
        profile_id = created.json()["result"]["id"]
        revision_id = _profile(client, {}, profile_id)["revisions"][0]["id"]
        profiled = {"profile_id": profile_id, "revision_id": revision_id}
    identifiers = ids(
        series_study, source_file_id=staged, entry="chibio-40-columns", batch_id=uuid4(), **profiled
    )
    if operation.path == "/api/upload":
        client = request.getfixturevalue("uploaded_sources")
    headers = authorized_headers(series_study.actor)

    def known_status(case, response):
        if response.status_code not in (400, 404, 409):
            return False
        detail = response.json().get("detail")
        malformed = (case.media_type == "multipart/form-data" and body_is_invalid(case)
                     and response.status_code == 400 and detail == "There was an error parsing the body")
        if operation.path == "/api/upload/file-kind":
            return malformed
        if operation.path.startswith("/api/source-profiles"):
            return (isinstance(case.body, bytes) and body_is_invalid(case)
                    and response.status_code == 400 and detail == "There was an error parsing the body")
        if operation.path.startswith("/api/source-file-batches"):
            return isinstance(case.body, bytes) and response.status_code == 400 and (
                detail == "There was an error parsing the body")
        return operation.path == "/api/upload" and (malformed or (
            response.status_code == 400
            and detail == "Only CSV files are supported" and isinstance(case.body, dict)
            and case.body.get("file_kind", "timeseries") != "ambr250_station"
            and "file" in case.body))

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
        if case.method == "DELETE" and case.path_parameters["source_file_id"] == staged:
            case.path_parameters["source_file_id"] = _staged_source(client)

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
@pytest.mark.parametrize("path", ["/api/upload/file-kind", "/api/upload"])
def test_pin_malformed_multipart(upload_environment, series_study, path):
    operation = next(op for op in OPERATIONS if op.path == path)
    check_case(operation.Case(
        headers=keyed(authorized_headers(series_study.actor)),
        body=[], media_type="multipart/form-data"), upload_environment, invalid_body=True)


STAGED_PINS = {
    "stage-type": ("POST", "/api/source-files", {"file": b"%PDF-1.7"}, 422, "source_file_type_unsupported"),
    "stage-signature": ("POST", "/api/source-files", {"file": b"PK\x03\x04 not a zip"}, 415, None),
    "stage-too-large": ("POST", "/api/source-files", {"file": b"PK\x03\x04 not a zip"}, 413, "upload_too_large"),
    "stage-malformed": ("POST", "/api/source-files", [], 400, None),
    "list-cursor": ("GET", "/api/source-files", None, 422, "invalid_cursor"),
    "read-missing": ("GET", "/api/source-files/{source_file_id}", None, 404, "not_found"),
    "delete-missing": ("DELETE", "/api/source-files/{source_file_id}", None, 404, "not_found"),
    "promote-missing": ("POST", "/api/upload", {"staged_file_id": "missing"}, 404, "not_found"),
    "promote-both": ("POST", "/api/upload", {"staged_file_id": "staged", "file": PLAIN_CSV}, 422,
                     "upload_source_invalid"),
    "promote-consumed": ("POST", "/api/upload", {"staged_file_id": "consumed"}, 409, "staged_file_consumed"),
}


@pytest.mark.parametrize("kind", sorted(STAGED_PINS))
def test_pin_staged_source_refusals(upload_environment, monkeypatch, kind):
    client = upload_environment
    method, path, body, status, code = STAGED_PINS[kind]
    operation = next(op for op in OPERATIONS if (op.method.upper(), op.path) == (method, path))
    staged = {"missing": str(uuid4()), "staged": _staged_source(client), "consumed": _staged_source(client)}
    promoted = client.post("/api/upload", headers=keyed({}), files={
        "staged_file_id": (None, staged["consumed"]), "timezone": (None, "UTC")})
    assert promoted.status_code == 202, promoted.text
    if kind == "stage-too-large":
        monkeypatch.setattr(upload_endpoint, "MAX_FILE_SIZE", 2)
    kwargs = {"headers": keyed({})}
    if isinstance(body, dict) and "staged_file_id" in body:
        body = {**body, "staged_file_id": staged[body["staged_file_id"]], "timezone": "UTC"}
    if body is not None:
        kwargs.update(body=body, media_type="multipart/form-data")
    if operation.path_parameters:
        kwargs["path_parameters"] = {"source_file_id": str(uuid4())}
    if kind == "list-cursor":
        kwargs["query"] = {"cursor": ""}

    response = check_case(operation.Case(**kwargs), client, invalid_body=body == [])

    assert response.status_code == status, response.text
    if code is not None:
        assert response.json()["detail"]["code"] == code


PREVIEW = "/api/source-files/{source_file_id}/preview"
INSPECTION = "/api/source-files/{source_file_id}/inspection"
PREVIEW_PINS = {
    "inspect-missing": ("GET", INSPECTION, False, None, 404, "not_found"),
    "inspect-bound": ("GET", INSPECTION, True, None, 413, "preview_bound_exceeded"),
    "preview-bound": ("POST", PREVIEW, True, {"layout_profile": CONTROLLER_GERMAN}, 413,
                      "preview_bound_exceeded"),
    "preview-missing": ("POST", PREVIEW, False, {"layout_profile": {}}, 404, "not_found"),
    "preview-profile": ("POST", PREVIEW, True, {"layout_profile": {"grammar_version": 1}}, 422,
                        "layout_profile_invalid"),
    "preview-too-large": ("POST", PREVIEW, True, {"layout_profile": {"pad": "x" * PREVIEW_BODY_BYTES}}, 413,
                          "source_file_preview_too_large"),
}


@pytest.mark.parametrize("kind", sorted(PREVIEW_PINS))
def test_pin_staged_source_preview_refusals(upload_environment, monkeypatch, kind):
    client = upload_environment
    method, path, staged, body, status, code = PREVIEW_PINS[kind]
    monkeypatch.setattr(source_file_preview, "PREVIEW_BYTES", {"delimited": 1, "workbook": 1})
    operation = next(op for op in OPERATIONS if (op.method.upper(), op.path) == (method, path))
    source_file_id = _staged_source(client) if staged else str(uuid4())
    kwargs = {"headers": keyed({}), "path_parameters": {"source_file_id": source_file_id}}
    if body is not None:
        kwargs.update(body=body, media_type="application/json")

    response = check_case(operation.Case(**kwargs), client)

    assert (response.status_code, response.json()["detail"]["code"]) == (status, code)
