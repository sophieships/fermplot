"""NUL refusals cover decoded request inputs before any route uses them."""

import pytest
from fastapi import Depends, FastAPI, File, Form, UploadFile
from fastapi.testclient import TestClient

from app.api.nul_characters import refuse_nul_characters
from app.api.refusals import refusal_handler
from app.kernel.refusals import Refusal

pytestmark = pytest.mark.core


@pytest.mark.parametrize(
    "method,path,kwargs,location",
    [
        ("GET", "/api/runs?tag=%00", {}, ["query", "tag"]),
        ("GET", "/api/runs?tag=%00&tag=clean", {}, ["query", "tag"]),
        ("GET", "/api/runs?%00=clean", {}, ["query", "\0"]),
        ("GET", "/api/runs/%00", {}, ["path"]),
        ("POST", "/api/runs/compare", {"json": {"name": "bad\0name"}}, ["body", "name"]),
        (
            "POST",
            "/api/runs/compare",
            {"json": {"metadata": [{"key": "\0"}]}},
            ["body", "metadata", 0, "key"],
        ),
        (
            "POST",
            "/api/runs/compare",
            {"json": {"metadata": [{"bad\0key": None}]}},
            ["body", "metadata", 0, "bad\0key"],
        ),
        (
            "POST",
            "/api/runs/compare",
            {
                "content": b'{"metadata":{"bad\\ud800\\u0000":null}}',
                "headers": {"content-type": "application/json"},
            },
            ["body", "metadata", "bad\ud800\0"],
        ),
        ("POST", "/api/runs/compare", {"json": [None, "\0"]}, ["body", 1]),
        ("POST", "/api/runs/compare", {"json": "\0"}, ["body"]),
        ("POST", "/api/boards", {"json": {"title": "\0"}}, ["body", "title"]),
        ("POST", "/api/upload", {"data": {"email": "bad\0email"}}, ["body", "email"]),
        (
            "POST",
            "/api/upload",
            {
                "content": "email=%00&email=clean",
                "headers": {"content-type": "application/x-www-form-urlencoded"},
            },
            ["body", "email"],
        ),
        ("POST", "/api/upload", {"data": {"bad\0key": "clean"}}, ["body", "bad\0key"]),
        ("POST", "/api/upload", {"files": {"description": (None, "\0")}}, ["body", "description"]),
        (
            "POST",
            "/api/upload",
            {
                "content": (
                    b'--boundary\r\nContent-Disposition: form-data; name="bad\0key"\r\n\r\n'
                    b"clean\r\n--boundary--\r\n"
                ),
                "headers": {"content-type": "multipart/form-data; boundary=boundary"},
            },
            ["body", "bad\0key"],
        ),
        (
            "POST",
            "/api/upload",
            {
                "content": (
                    b'--boundary\r\nContent-Disposition: form-data; name="file"; filename="bad\0name.csv"'
                    b"\r\n\r\nclean\r\n--boundary--\r\n"
                ),
                "headers": {"content-type": "multipart/form-data; boundary=boundary"},
            },
            ["body", "file"],
        ),
        (
            "POST",
            "/api/runs/compare",
            {
                "content": b'{"name":"\\u0000"}',
                "headers": {"content-type": "application/problem+json; charset=utf-8"},
            },
            ["body", "name"],
        ),
    ],
)
def test_nul_is_refused_at_the_application_boundary(api_client, method, path, kwargs, location):
    response = api_client(lifespan=False).request(method, path, **kwargs)
    assert response.status_code == 422
    assert response.json() == {"detail": {"code": "nul_character", "location": location}}


def test_sample_metadata_object_key_is_refused(api_client):
    response = api_client(lifespan=False).post(
        "/api/runs/00000000-0000-0000-0000-000000000001/samples",
        json={"sample_code": "S-1", "sample_time_hours": 0, "metadata": {"\0": None}},
    )
    assert response.status_code == 422
    assert response.json() == {
        "detail": {
            "code": "nul_character",
            "location": ["body", "metadata", "\0"],
        }
    }


def test_clean_bodies_reach_the_handler_unchanged_and_unparsed_bodies_never_do():
    app = FastAPI(dependencies=[Depends(refuse_nul_characters)])
    app.add_exception_handler(Refusal, refusal_handler)
    received = []

    @app.post("/json")
    async def echo_json(payload: dict):
        received.append(payload)
        return payload

    @app.post("/upload")
    async def echo_upload(description: str = Form(), file: UploadFile = File()):
        return {
            "description": description,
            "name": file.filename,
            "contents": (await file.read()).decode(),
        }

    client = TestClient(app)
    clean = {"metadata": [None, "\\u0000", "%00", "é"], "key\\u0000": {"n": 1}}
    response = client.post("/json?tag=%2500", json=clean)
    assert response.status_code == 200
    assert response.json() == {"metadata": [None, "\\u0000", "%00", "é"], "key\\u0000": {"n": 1}}

    response = client.post("/json", content=b'{"name":"\\u0000"}')
    assert response.status_code == 422
    assert received == [{"metadata": [None, "\\u0000", "%00", "é"], "key\\u0000": {"n": 1}}]

    response = client.post(
        "/upload", data={"description": "clean"}, files={"file": ("run.csv", b"file\0contents")}
    )
    assert response.status_code == 200
    assert response.json() == {
        "description": "clean",
        "name": "run.csv",
        "contents": "file\x00contents",
    }
