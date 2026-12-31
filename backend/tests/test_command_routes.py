"""Route families retain their validation, cache and admission boundaries."""

import json

import pytest
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.api.endpoints import (
    artifacts,
    experiment_design,
    experiment_responses,
    response_input_discovery,
    response_preview,
    scientific_queries,
)
from app.api.refusals import refusal_handler
from app.db.database import ScientificReadUnavailable
from app.kernel.refusals import Refusal, RefusalKind
from app.main import _validation_error_handler, app
from app.schemas.scientific_queries import QueryRefusal
from app.services.scientific_queries import QueryRefused

pytestmark = pytest.mark.core


class Payload(BaseModel):
    value: int
    password: int = 0
    refuse: bool = False


def _app(family, endpoint, *, dependencies=()):
    app = FastAPI(
        exception_handlers={
            RequestValidationError: _validation_error_handler,
            Refusal: refusal_handler,
        }
    )
    router = APIRouter(route_class=family.router.route_class)
    router.add_api_route(
        "/probe",
        endpoint,
        methods=["POST", "PATCH"],
        dependencies=list(dependencies),
    )
    app.include_router(router)
    return app


@pytest.mark.parametrize(
    "family,code,private",
    [
        (artifacts, "invalid_artifact_request", True),
        (scientific_queries, "invalid_scientific_query", True),
        (response_preview, "preview_validation_failed", True),
        (response_input_discovery, "invalid_response_input_selection", True),
        (experiment_design, "design_validation_failed", False),
        (experiment_responses, "response_validation_failed", False),
    ],
)
def test_route_family_preserves_validation_and_cache_policy(family, code, private):
    def endpoint(payload: Payload, offset: int = Query(0, ge=0, le=100)):
        headers = {"Cache-Control": "public", "Retry-After": "3"}
        if payload.refuse:
            raise HTTPException(409, detail={"code": "refused"}, headers=headers)
        return JSONResponse({"accepted": payload.value}, headers=headers)

    client = TestClient(_app(family, endpoint))
    accepted = client.post("/probe", json={"value": 1})
    refused = client.post("/probe", json={"value": 1, "refuse": True})
    assert accepted.status_code == 200 and accepted.json() == {"accepted": 1}
    assert refused.status_code == 409 and refused.json() == {"detail": {"code": "refused"}}
    for response in (accepted, refused):
        assert response.headers["cache-control"] == ("private, no-store" if private else "public")
        assert response.headers["retry-after"] == "3"
    invalid = client.post("/probe", json={"value": 1, "password": "secret"})
    assert invalid.status_code == 422
    if private:
        assert invalid.json() == {
            "detail": {"code": code, "message": "Check the request fields and try again."}
        }
        assert invalid.headers["cache-control"] == "private, no-store"
    else:
        assert invalid.json() == {
            "detail": {
                "code": code,
                "errors": [{"pointer": "/password", "code": "int_parsing"}],
                "error_total": 1,
            }
        }
        assert "cache-control" not in invalid.headers
    for offset, error in ((-1, "greater_than_equal"), (101, "less_than_equal")):
        outside = client.post("/probe", params={"offset": offset}, json={"value": 1})
        assert outside.status_code == 422
        (detail,) = outside.json()["detail"]
        assert (detail["loc"], detail["type"]) == (["query", "offset"], error)


@pytest.mark.parametrize(
    "family",
    [
        artifacts,
        scientific_queries,
        response_preview,
        response_input_discovery,
    ],
)
@pytest.mark.parametrize("error_type", [QueryRefused, ScientificReadUnavailable])
def test_scientific_refusals_render_privately_in_every_family(family, error_type):
    refusal = QueryRefusal(limit="request_bytes", requested=2, allowed=1)

    def endpoint():
        if error_type is QueryRefused:
            raise QueryRefused([refusal], kind=RefusalKind.TOO_LARGE)
        raise ScientificReadUnavailable()

    response = TestClient(_app(family, endpoint)).post("/probe")
    assert response.headers["cache-control"] == "private, no-store"
    if error_type is QueryRefused:
        assert response.status_code == 413
        assert response.json() == {
            "detail": {
                "code": "scientific_query_refused",
                "refusals": [refusal.model_dump()],
            }
        }
    else:
        assert response.status_code == 503
        assert response.json() == {"detail": {"code": "scientific_read_unavailable"}}
        assert response.headers["retry-after"] == "1"


@pytest.mark.parametrize(
    "family,member",
    [
        (experiment_design, "UnitUpsert"),
        (experiment_responses, "ResponseUpsert"),
    ],
)
def test_batch_diagnostics_bound_and_escape_the_family_pointers(family, member):
    def endpoint():
        raise RequestValidationError(
            [
                {"loc": ("body", "items", index, member, "a~/b"), "type": "missing"}
                for index in range(102)
            ]
        )

    response = TestClient(_app(family, endpoint)).post("/probe")
    assert response.status_code == 422 and "cache-control" not in response.headers
    detail = response.json()["detail"]
    assert detail["error_total"] == 102 and len(detail["errors"]) == 100
    assert detail["errors"][0] == {"pointer": "/items/0/a~0~1b", "code": "missing"}
    assert detail["errors"][-1]["pointer"] == "/items/99/a~0~1b"


async def _stream_request(app, chunks, *, method="POST", path="/probe", declared_length=None):
    messages, consumed = [], []
    iterator = iter(enumerate(chunks))

    async def receive():
        index, chunk = next(iterator)
        consumed.append(index)
        if isinstance(chunk, Exception):
            raise chunk
        if chunk is None:
            return {"type": "http.disconnect"}
        return {"type": "http.request", "body": chunk, "more_body": index < len(chunks) - 1}

    async def send(message):
        messages.append(message)

    headers = [(b"content-type", b"application/json")]
    if declared_length is not None:
        headers.append((b"content-length", str(declared_length).encode()))
    await app(
        {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": method,
            "scheme": "http",
            "path": path,
            "root_path": "",
            "query_string": b"",
            "headers": headers,
            "server": ("test", 80),
            "client": ("test", 1),
        },
        receive,
        send,
    )
    start = next(message for message in messages if message["type"] == "http.response.start")
    body = b"".join(message.get("body", b"") for message in messages)
    return start["status"], json.loads(body), dict(start["headers"]), consumed


async def test_browser_report_disconnect_during_body_read_is_a_parse_error(caplog):
    status, body, _, consumed = await _stream_request(
        app,
        [b'{"message": "partial', None],
        path="/api/browser-errors",
    )

    assert status == 400
    assert body == {"detail": "There was an error parsing the body"}
    assert consumed == [0, 1]
    assert not caplog.records


@pytest.mark.parametrize(
    "family,limit,code",
    [
        (response_preview, 64 * 1024, "preview_request_too_large"),
        (experiment_design, 4 * 1024 * 1024, "command_body_too_large"),
    ],
)
async def test_stream_limit_precedes_parsing_and_dependencies_and_keeps_method_scope(
    family, limit, code
):
    calls = []

    def authorize():
        calls.append("authorized")

    def endpoint(payload: Payload):
        return {"accepted": payload.value}

    app = _app(family, endpoint, dependencies=[Depends(authorize)])
    payload = b'{"value":1}'
    at_limit = payload + b" " * (limit - len(payload))
    status, body, _, _ = await _stream_request(app, [at_limit[:3], at_limit[3:]])
    assert status == 200 and body == {"accepted": 1} and calls == ["authorized"]
    calls.clear()
    status, body, headers, consumed = await _stream_request(app, [b"!" * limit, b"!", b"unread"])
    assert status == 413 and body == {"detail": {"code": code}}
    assert calls == [] and consumed == [0, 1]
    assert headers.get(b"cache-control") == (
        b"private, no-store" if family is response_preview else None
    )
    status, _, _, _ = await _stream_request(app, [at_limit + b" "], method="PATCH")
    assert status == (413 if family is response_preview else 200)


async def test_query_body_limit_remains_a_content_length_dependency_after_parsing():
    calls = []

    def authorize():
        calls.append("authorized")

    def endpoint(payload: Payload):
        return {"accepted": payload.value}

    app = _app(
        scientific_queries,
        endpoint,
        dependencies=[
            Depends(scientific_queries.require_bounded_request),
            Depends(authorize),
        ],
    )
    limit = 64 * 1024
    status, _, _, _ = await _stream_request(app, [b'{"value":1}' + b" " * limit])
    assert status == 200 and calls == ["authorized"]
    calls.clear()
    status, body, _, _ = await _stream_request(app, [b'{"value":1}'], declared_length=limit + 1)
    assert status == 413 and body["detail"]["refusals"] == [
        {"limit": "request_bytes", "requested": limit + 1, "allowed": limit},
    ]
    assert calls == []
    status, body, _, _ = await _stream_request(app, [b"invalid"], declared_length=limit + 1)
    assert status == 422 and body == {
        "detail": {
            "code": "invalid_scientific_query",
            "message": "Check the request fields and try again.",
        }
    }


@pytest.mark.parametrize("family", [response_preview, experiment_design])
async def test_stream_errors_remain_outside_endpoint_http_policy(family):
    def endpoint(payload: Payload):
        return {"accepted": payload.value}

    status, body, headers, _ = await _stream_request(
        _app(family, endpoint),
        [
            HTTPException(408, detail={"code": "stream_timeout"}, headers={"Retry-After": "2"}),
        ],
    )
    assert status == 408 and body == {"detail": {"code": "stream_timeout"}}
    assert headers[b"retry-after"] == b"2" and b"cache-control" not in headers
