"""Golden-contract coverage for file uploads."""

import json
from pathlib import Path
from uuid import uuid4

import pytest
from hypothesis import given
from schemathesis.specs.openapi import checks as openapi_checks

from app.schemas.source_files import PREVIEW_BODY_BYTES
from app.services import source_file_preview, upload_storage
from tests.contract_conformance._harness import (
    authorized_headers,
    cases,
    check_case,
    operations,
    registered,
    schema,
    settings,
)
from tests.layout_profile_fixtures import CONTROLLER_GERMAN
from tests.unit_resolution_support import keyed
from tests.upload_fixtures import PLAIN_CSV, _plain_upload, _profile, _propose, _upload_capacity

pytestmark = pytest.mark.integration
OPERATIONS = operations(tag="upload")


def _staged_source(client):
    response = client.post(
        "/api/source-files",
        headers=keyed({}),
        files={"file": ("staged.csv", PLAIN_CSV, "text/csv")},
    )
    assert response.status_code == 201, response.text
    return response.json()["result"]["id"]


@pytest.fixture
def upload_environment(series_study, authed_client, monkeypatch, tmp_path):
    """Configure retained storage through the shared upload capacity helper."""
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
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
            if kind == "timeseries"
            else client.post(
                "/api/upload",
                headers=keyed({}),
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
        series_study,
        source_file_id=staged,
        entry="chibio-40-columns",
        batch_id=uuid4(),
        split_id=uuid4(),
        **profiled,
    )
    if operation.path == "/api/upload":
        client = request.getfixturevalue("uploaded_sources")
    headers = authorized_headers(series_study.actor)

    def known_body(case, response):
        if response.status_code != 422:
            return False
        detail = response.json().get("detail")
        if not isinstance(detail, dict):
            return False
        return (
            operation.path == "/api/upload"
            and detail.get("code") == "invalid_upload_destination"
            and isinstance(case.body, dict)
            and "destination" in case.body
        )

    known = (("body-schema", known_body),)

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


@pytest.mark.parametrize("missing,expected", [(False, 200), (True, 404)])
def test_pin_revision_sources(upload_environment, series_study, ids, missing, expected):
    client = upload_environment
    created = _propose(client, {}, _staged_source(client))
    assert created.status_code == 201, created.text
    profile = created.json()["result"]["id"]
    revision = _profile(client, {}, profile)["revisions"][0]["id"]
    identifiers = ids(series_study, profile_id=profile, revision_id=revision)
    path = "/api/source-profiles/{profile_id}/revisions/{revision_id}/sources"
    parameters = {name: identifiers[name][missing] for name in ("profile_id", "revision_id")}
    case = schema[path]["get"].Case(
        path_parameters=parameters, headers=authorized_headers(series_study.actor)
    )

    response = check_case(case, client)

    assert response.status_code == expected, response.text
    assert response.json() == (
        {"detail": {"code": "not_found"}}
        if missing
        else {"data_sources": [], "total": 0, "limit": 100, "offset": 0}
    )


@pytest.mark.parametrize(
    "body",
    [
        pytest.param({"file": b"", "destination": "0"}, id="destination"),
        pytest.param({"file": b"", "ambr_options": "0"}, id="ambr-options-timeseries"),
        pytest.param({"file": b"", "file_kind": "ambr250_station"}, id="ambr-timezone"),
        pytest.param(
            {"file": b"", "file_kind": "ambr250_station", "ambr_options": "0"},
            id="ambr-options-station",
        ),
    ],
)
def test_pin_upload_refusals(upload_environment, body):
    operation = next(op for op in OPERATIONS if op.path == "/api/upload")
    check_case(
        operation.Case(body=body, media_type="multipart/form-data", headers=keyed({})),
        upload_environment,
    )


@pytest.mark.parametrize(
    ("fields", "code"),
    [
        pytest.param({}, "upload_csv_extension_unsupported", id="plain"),
        pytest.param(
            {"file_kind": "ambr250_station", "timezone": "UTC"},
            "ambr_zip_extension_unsupported",
            id="station",
        ),
        pytest.param(
            {
                "file_kind": "assay",
                "assay_reader": json.dumps(
                    {"reader": "cedex_bio_ht", "analytes": {"ODB": "od_600"}}
                ),
            },
            "assay_reader_extension_unsupported",
            id="assay-reader",
        ),
    ],
)
def test_pin_upload_extension_refusals(upload_environment, fields, code):
    operation = next(op for op in OPERATIONS if op.path == "/api/upload")
    response = check_case(
        operation.Case(
            body={"file": b"", **fields}, media_type="multipart/form-data", headers=keyed({})
        ),
        upload_environment,
    )

    assert (response.status_code, response.json()["detail"]["code"]) == (422, code)


def test_pin_upload_station_channel_refusal(upload_environment, ambr_station_zip):
    operation = next(op for op in OPERATIONS if op.path == "/api/upload")
    form = {
        "file_kind": "ambr250_station",
        "timezone": "UTC",
        "ambr_options": json.dumps({"channels": ["Temperature_SP (°C)"]}),
    }
    case = operation.Case(body=form, media_type="multipart/form-data", headers=keyed({}))
    archive = ambr_station_zip().read_bytes()

    response = upload_environment.post(
        "/api/upload",
        headers=case.headers,
        files={"file": ("station.zip", archive, "application/zip")},
        data=form,
    )

    case.validate_response(response, checks=[openapi_checks.response_schema_conformance])
    assert (response.status_code, response.json()["detail"]["code"]) == (
        422,
        "ambr_channel_setpoint",
    )


def test_pin_upload_layout_refusal(upload_environment):
    operation = next(op for op in OPERATIONS if op.path == "/api/upload")
    case = operation.Case(
        body={"file": PLAIN_CSV, "layout_profile": "null"},
        media_type="multipart/form-data",
        headers=keyed({}),
    )

    response = check_case(case, upload_environment)

    assert (response.status_code, response.json()["detail"]["code"]) == (
        422,
        "layout_profile_invalid",
    )


def test_pin_split_without_layout(upload_environment):
    path = "/api/source-files/{source_file_id}/split"
    operation = schema[path]["post"]
    case = operation.Case(
        path_parameters={"source_file_id": _staged_source(upload_environment)},
        body={"rows": [{"series": "0", "destination": None, "new_run_name": ""}]},
        media_type="application/json",
        headers=keyed({}),
    )

    response = check_case(case, upload_environment)

    assert (response.status_code, response.json()["detail"]["code"]) == (
        422,
        "invalid_source_file_split_request",
    )


STAGED_PINS = {
    "stage-type": (
        "POST",
        "/api/source-files",
        {"file": b"%PDF-1.7"},
        422,
        "source_file_type_unsupported",
    ),
    "stage-signature": ("POST", "/api/source-files", {"file": b"PK\x03\x04 not a zip"}, 415, None),
    "stage-too-large": (
        "POST",
        "/api/source-files",
        {"file": b"PK\x03\x04 not a zip"},
        413,
        "upload_too_large",
    ),
    "list-cursor": ("GET", "/api/source-files", None, 422, "invalid_cursor"),
    "read-missing": ("GET", "/api/source-files/{source_file_id}", None, 404, "not_found"),
    "delete-missing": ("DELETE", "/api/source-files/{source_file_id}", None, 404, "not_found"),
    "promote-missing": ("POST", "/api/upload", {"staged_file_id": "missing"}, 404, "not_found"),
    "promote-both": (
        "POST",
        "/api/upload",
        {"staged_file_id": "staged", "file": PLAIN_CSV},
        422,
        "upload_source_invalid",
    ),
    "promote-consumed": (
        "POST",
        "/api/upload",
        {"staged_file_id": "consumed"},
        409,
        "staged_file_consumed",
    ),
}


@pytest.mark.parametrize("kind", sorted(STAGED_PINS))
def test_pin_staged_source_refusals(upload_environment, monkeypatch, kind):
    client = upload_environment
    method, path, body, status, code = STAGED_PINS[kind]
    operation = next(op for op in OPERATIONS if (op.method.upper(), op.path) == (method, path))
    staged = {
        "missing": str(uuid4()),
        "staged": _staged_source(client),
        "consumed": _staged_source(client),
    }
    promoted = client.post(
        "/api/upload",
        headers=keyed({}),
        files={"staged_file_id": (None, staged["consumed"]), "timezone": (None, "UTC")},
    )
    assert promoted.status_code == 202, promoted.text
    if kind == "stage-too-large":
        monkeypatch.setattr(upload_storage, "MAX_FILE_SIZE", 2)
    kwargs = {"headers": keyed({})}
    if isinstance(body, dict) and "staged_file_id" in body:
        body = {**body, "staged_file_id": staged[body["staged_file_id"]], "timezone": "UTC"}
    if body is not None:
        kwargs.update(body=body, media_type="multipart/form-data")
    if operation.path_parameters:
        kwargs["path_parameters"] = {"source_file_id": str(uuid4())}
    if kind == "list-cursor":
        kwargs["query"] = {"cursor": ""}

    response = check_case(operation.Case(**kwargs), client)

    assert response.status_code == status, response.text
    if code is not None:
        assert response.json()["detail"]["code"] == code


PREVIEW = "/api/source-files/{source_file_id}/preview"
INSPECTION = "/api/source-files/{source_file_id}/inspection"
PREVIEW_PINS = {
    "inspect-missing": ("GET", INSPECTION, False, None, 404, "not_found"),
    "inspect-bound": ("GET", INSPECTION, True, None, 413, "preview_bound_exceeded"),
    "preview-bound": (
        "POST",
        PREVIEW,
        True,
        {"layout_profile": CONTROLLER_GERMAN},
        413,
        "preview_bound_exceeded",
    ),
    "preview-missing": ("POST", PREVIEW, False, {"layout_profile": {}}, 404, "not_found"),
    "preview-profile": (
        "POST",
        PREVIEW,
        True,
        {"layout_profile": {"grammar_version": 1}},
        422,
        "layout_profile_invalid",
    ),
    "preview-too-large": (
        "POST",
        PREVIEW,
        True,
        {"layout_profile": {"pad": "x" * PREVIEW_BODY_BYTES}},
        413,
        "source_file_preview_too_large",
    ),
}


STATION_CHANNELS = "/api/source-files/{source_file_id}/ambr-channels"
STATION_CHANNEL_PINS = {
    "station": ("station.zip", 200, None),
    "missing": (None, 404, "not_found"),
    "not-a-zip": ("staged.csv", 422, "ambr_zip_invalid"),
}


@pytest.mark.parametrize("kind", sorted(STATION_CHANNEL_PINS))
def test_pin_staged_station_channels(upload_environment, ambr_station_zip, kind):
    client = upload_environment
    name, status, code = STATION_CHANNEL_PINS[kind]
    operation = next(op for op in OPERATIONS if op.path == STATION_CHANNELS)
    source_file_id = str(uuid4())
    if name == "station.zip":
        staged = client.post(
            "/api/source-files",
            headers=keyed({}),
            files={"file": (name, ambr_station_zip().read_bytes(), "application/zip")},
        )
        assert staged.status_code == 201, staged.text
        source_file_id = staged.json()["result"]["id"]
    elif name is not None:
        source_file_id = _staged_source(client)
    case = operation.Case(headers=keyed({}), path_parameters={"source_file_id": source_file_id})

    response = check_case(case, client)

    assert response.status_code == status, response.text
    if code is not None:
        assert response.json()["detail"]["code"] == code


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


CEDEX = Path(__file__).parents[1] / "fixtures" / "analysers" / "roche_cedex_bioht_example04.txt"
KEY_PINS = {
    "keys-real": ("cedex", 200, None),
    "keys-format": ("csv", 422, "bio_ht_title_invalid"),
    "keys-missing": (None, 404, "not_found"),
}


@pytest.mark.parametrize("kind", sorted(KEY_PINS))
def test_pin_assay_reader_keys(upload_environment, kind):
    client = upload_environment
    staged, status, code = KEY_PINS[kind]
    operation = next(
        op for op in OPERATIONS if op.path == "/api/source-files/{source_file_id}/assay-reader-keys"
    )
    if staged == "cedex":
        response = client.post(
            "/api/source-files",
            headers=keyed({}),
            files={"file": (CEDEX.name, CEDEX.read_bytes(), "text/plain")},
        )
        assert response.status_code == 201, response.text
        source_file_id = response.json()["result"]["id"]
    else:
        source_file_id = _staged_source(client) if staged == "csv" else str(uuid4())
    case = operation.Case(
        path_parameters={"source_file_id": source_file_id},
        query={"reader": "cedex_bio_ht"},
        headers=keyed({}),
    )

    response = check_case(case, client)

    assert response.status_code == status, response.text
    if code is not None:
        assert response.json()["detail"]["code"] == code
