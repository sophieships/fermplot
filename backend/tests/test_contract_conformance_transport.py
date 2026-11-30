"""Multipart failures retain their encoded request body for contract checks and repros."""

import base64
import json

import pytest
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from tests.contract_conformance import _harness

pytestmark = pytest.mark.core


def test_early_multipart_response_records_the_uploaded_file(monkeypatch, tmp_path):
    async def reject(_request):
        return JSONResponse({"detail": "upload refused"}, status_code=500)

    application = Starlette(routes=[Route("/api/upload/file-kind", reject, methods=["POST"])])
    monkeypatch.setattr(_harness, "ROOT", tmp_path)
    (tmp_path / "backend").mkdir()
    operation = _harness.schema["/api/upload/file-kind"]["post"]
    case = operation.Case(body={"file": b"time,od\n0,1\n"}, media_type="multipart/form-data")

    with TestClient(application) as client:
        with pytest.raises(AssertionError, match="server-error"):
            _harness.check_case(case, client)

    repros = [
        json.loads(path.read_text())
        for path in (tmp_path / "backend/.contract-conformance").glob("*.json")
    ]
    repro = next(item for item in repros if item.get("class") == "server-error")
    part = next(item for item in repro["body"]["parts"] if item["name"] == "file")
    assert repro["body"]["encoding"] == "multipart-parts"
    assert base64.b64decode(part["base64"]) == b"time,od\n0,1\n"


@pytest.mark.parametrize("extra,expected", [(0, ["0"]), (1.5, ["1.5"]), ([0, 1.5], ["0", "1.5"])])
def test_multipart_numeric_fields_reach_the_application(monkeypatch, tmp_path, extra, expected):
    received = {}

    async def reject(request):
        async with request.form() as form:
            received["extra"] = form.getlist("extra")
            received["file"] = await form["file"].read()
        return JSONResponse({"detail": "upload refused"}, status_code=500)

    application = Starlette(routes=[Route("/api/upload/file-kind", reject, methods=["POST"])])
    monkeypatch.setattr(_harness, "ROOT", tmp_path)
    (tmp_path / "backend").mkdir()
    operation = _harness.schema["/api/upload/file-kind"]["post"]
    case = operation.Case(
        body={"file": b"time,od\n0,1\n", "extra": extra}, media_type="multipart/form-data"
    )

    with TestClient(application) as client:
        with pytest.raises(AssertionError, match="server-error"):
            _harness.check_case(case, client)

    assert received["extra"] == expected
    assert received["file"] == b"time,od\n0,1\n"


def test_serialized_binary_field_is_not_an_invalid_body(monkeypatch, tmp_path):
    received = []

    async def accept(request):
        async with request.form() as form:
            received.append(await form["file"].read())
        return JSONResponse({"file_kind": None})

    application = Starlette(routes=[Route("/api/upload/file-kind", accept, methods=["POST"])])
    monkeypatch.setattr(_harness, "ROOT", tmp_path)
    (tmp_path / "backend").mkdir()
    operation = _harness.schema["/api/upload/file-kind"]["post"]
    case = operation.Case(body={"file": False}, media_type="multipart/form-data")

    with TestClient(application) as client:
        _harness.check_case(case, client, invalid_body=True)

    assert received == [b"false"]


@pytest.mark.parametrize("body", [{}, b"malformed multipart"])
def test_invalid_multipart_acceptance_is_still_recorded(monkeypatch, tmp_path, body):
    async def accept(_request):
        return JSONResponse({"file_kind": None})

    application = Starlette(routes=[Route("/api/upload/file-kind", accept, methods=["POST"])])
    monkeypatch.setattr(_harness, "ROOT", tmp_path)
    (tmp_path / "backend").mkdir()
    operation = _harness.schema["/api/upload/file-kind"]["post"]
    case = operation.Case(body=body, media_type="multipart/form-data")

    with TestClient(application) as client:
        with pytest.raises(AssertionError, match="accepts-invalid"):
            _harness.check_case(case, client, invalid_body=True)

    repros = [
        json.loads(path.read_text())
        for path in (tmp_path / "backend/.contract-conformance").glob("*.json")
    ]
    assert any(item.get("class") == "accepts-invalid" for item in repros)
