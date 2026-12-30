"""Golden-contract coverage for file uploads."""

import json
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from hypothesis import given
from schemathesis.core import NOT_SET
from schemathesis.specs.openapi import checks as openapi_checks

from app.schemas.source_files import PREVIEW_BODY_BYTES
from app.services import source_file_preview, upload_storage
from tests.contract_conformance._harness import (
    authorized_headers,
    cases,
    check_case,
    operation_key,
    operations,
    refusal,
    registered,
    schema,
    send,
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


PROFILE = "/api/source-profiles/{profile_id}/revisions/{revision_id}/sources"
STAGED = "/api/source-files/{source_file_id}"
MULTIPART = "multipart/form-data"
CEDEX = Path(__file__).parents[1] / "fixtures" / "analysers" / "roche_cedex_bioht_example04.txt"


def _stage(client, name, content, media):
    staged = client.post(
        "/api/source-files", headers=keyed({}), files={"file": (name, content, media)}
    )
    assert staged.status_code == 201, staged.text
    return staged.json()["result"]["id"]


def _form(client, path, body):
    case = schema[path]["post"].Case(body=body, media_type=MULTIPART, headers=keyed({}))
    return check_case(case, client)


def test_stored_sources_are_read(upload_environment, ambr_station_zip):
    client = upload_environment
    created = _propose(client, {}, _staged_source(client))
    assert created.status_code == 201, created.text
    profile = created.json()["result"]["id"]
    revision = _profile(client, {}, profile)["revisions"][0]["id"]
    sources = send(
        client, {}, f"GET {PROFILE}", path={"profile_id": profile, "revision_id": revision}
    )
    assert sources.json() == {"data_sources": [], "total": 0, "limit": 100, "offset": 0}

    archive = ambr_station_zip().read_bytes()
    station = {"source_file_id": _stage(client, "station.zip", archive, "application/zip")}
    channels = send(client, {}, f"GET {STAGED}/ambr-channels", path=station)
    assert channels.status_code == 200, channels.text
    report = {"source_file_id": _stage(client, CEDEX.name, CEDEX.read_bytes(), "text/plain")}
    keys = send(
        client, {}, f"GET {STAGED}/assay-reader-keys", path=report, query={"reader": "cedex_bio_ht"}
    )
    assert keys.status_code == 200, keys.text


def test_source_requests_for_a_missing_row_answer_not_found(upload_environment):
    client = upload_environment
    staged = [operation for operation in OPERATIONS if operation.path.startswith(STAGED)]
    answers = {}
    for operation in staged:
        key = operation_key(operation)
        if key in {f"POST {STAGED}/split", f"POST {STAGED}/split/preview"}:
            continue
        body = {"layout_profile": {}} if operation.body else NOT_SET
        if key.endswith("specified-schema"):
            body = {"timezone": "UTC"}
        query = {"reader": "cedex_bio_ht"} if key.endswith("reader-keys") else None
        answers[key] = refusal(send(client, {}, key, query=query, body=body))
    answers["revision"] = refusal(send(client, {}, f"GET {PROFILE}"))
    promoted = {"staged_file_id": str(uuid4()), "timezone": "UTC"}
    answers["promotion"] = refusal(_form(client, "/api/upload", promoted))

    assert answers == dict.fromkeys(answers, (404, "not_found"))


def test_upload_form_refusals_conform(upload_environment, ambr_station_zip):
    client = upload_environment
    consumed = _staged_source(client)
    promoted = client.post(
        "/api/upload",
        headers=keyed({}),
        files={"staged_file_id": (None, consumed), "timezone": (None, "UTC")},
    )
    assert promoted.status_code == 202, promoted.text
    station = {"file_kind": "ambr250_station", "timezone": "UTC"}
    reader = json.dumps({"reader": "cedex_bio_ht", "analytes": {"ODB": "od_600"}})
    for body, expected in (
        ({"file": b""}, (422, "upload_csv_extension_unsupported")),
        ({"file": b"", **station}, (422, "ambr_zip_extension_unsupported")),
        (
            {"file": b"", "file_kind": "assay", "assay_reader": reader},
            (422, "assay_reader_extension_unsupported"),
        ),
        ({"file": PLAIN_CSV, "layout_profile": "null"}, (422, "layout_profile_invalid")),
        (
            {"staged_file_id": _staged_source(client), "file": PLAIN_CSV, "timezone": "UTC"},
            (422, "upload_source_invalid"),
        ),
        ({"staged_file_id": consumed, "timezone": "UTC"}, (409, "staged_file_consumed")),
    ):
        assert refusal(_form(client, "/api/upload", body)) == expected, body
    for body in (
        {"file": b"", "destination": "0"},
        {"file": b"", "ambr_options": "0"},
        {"file": b"", "file_kind": "ambr250_station"},
    ):
        assert _form(client, "/api/upload", body).status_code == 422, body

    form: dict[str, Any] = {
        **station,
        "ambr_options": json.dumps({"channels": ["Temperature_SP (°C)"]}),
    }
    headers = keyed({})
    case = schema["/api/upload"]["post"].Case(body=form, media_type=MULTIPART, headers=headers)
    archive = ("station.zip", ambr_station_zip().read_bytes(), "application/zip")
    response = client.post("/api/upload", headers=headers, files={"file": archive}, data=form)
    case.validate_response(response, checks=[openapi_checks.response_schema_conformance])
    assert refusal(response) == (422, "ambr_channel_setpoint")


def test_staged_source_refusals_conform(upload_environment, monkeypatch):
    client = upload_environment
    source = {"source_file_id": _staged_source(client)}
    preview = f"POST {STAGED}/preview"
    split = {"rows": [{"series": "0", "destination": None, "new_run_name": ""}]}
    not_a_zip = {"file": b"PK\x03\x04 not a zip"}
    unsupported = _form(client, "/api/source-files", {"file": b"%PDF-1.7"})
    assert refusal(unsupported) == (422, "source_file_type_unsupported")
    assert _form(client, "/api/source-files", not_a_zip).status_code == 415
    keys = f"GET {STAGED}/assay-reader-keys"
    not_a_report = send(client, {}, keys, path=source, query={"reader": "cedex_bio_ht"})
    assert refusal(not_a_report) == (422, "bio_ht_title_invalid")
    monkeypatch.setattr(source_file_preview, "PREVIEW_BYTES", {"delimited": 1, "workbook": 1})
    for key, query, body, expected in (
        ("GET /api/source-files", {"cursor": ""}, NOT_SET, (422, "invalid_cursor")),
        (f"POST {STAGED}/split", None, split, (422, "invalid_source_file_split_request")),
        (f"GET {STAGED}/ambr-channels", None, NOT_SET, (422, "ambr_zip_invalid")),
        (f"GET {STAGED}/inspection", None, NOT_SET, (413, "preview_bound_exceeded")),
        (preview, None, {"layout_profile": CONTROLLER_GERMAN}, (413, "preview_bound_exceeded")),
        (
            preview,
            None,
            {"layout_profile": {"grammar_version": 1}},
            (422, "layout_profile_invalid"),
        ),
        (
            preview,
            None,
            {"layout_profile": {"pad": "x" * PREVIEW_BODY_BYTES}},
            (413, "source_file_preview_too_large"),
        ),
    ):
        response = send(client, {}, key, path=source, query=query, body=body)
        assert refusal(response) == expected, (key, query)
    monkeypatch.setattr(upload_storage, "MAX_FILE_SIZE", 2)
    assert refusal(_form(client, "/api/source-files", not_a_zip)) == (413, "upload_too_large")
