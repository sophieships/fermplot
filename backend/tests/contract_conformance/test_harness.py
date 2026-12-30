"""The harness rejects malformed refusal bodies and accepts only the disabled-session 503."""

import pytest
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.testclient import TestClient

from tests.contract_conformance import _harness

SESSION_OFF = {"code": "session_login_unavailable"}


@pytest.fixture
def answer(monkeypatch, tmp_path):
    """Check one GET or POST case against a server that always answers the given refusal."""
    monkeypatch.setattr(_harness, "ROOT", tmp_path)
    (tmp_path / "backend").mkdir()

    def check(method, path, status, detail, **kwargs):
        async def refuse(_request):
            return JSONResponse({"detail": detail}, status_code=status)

        operation = _harness.schema[path][method]
        case = operation.Case(
            path_parameters={
                parameter.name: "00000000-0000-4000-8000-000000000001"
                for parameter in operation.path_parameters
            }
        )
        if operation.body:
            case.body = {}
            case.media_type = "application/json"
        application = Starlette()
        application.add_route("/{path:path}", refuse, methods=[method.upper()])
        with TestClient(application) as client:
            return _harness.check_case(case, client, **kwargs)

    return check


@pytest.mark.parametrize(
    "method,path,code",
    [
        ("post", "/api/experiments/move-runs", "design_validation_failed"),
        ("get", "/api/experiments/{experiment_id}/matrix", "invalid_matrix_selection"),
        ("put", "/api/experiments/{experiment_id}/responses", "response_validation_failed"),
    ],
)
def test_a_refusal_with_a_non_string_message_fails_the_body_schema(answer, method, path, code):
    assert answer(method, path, 422, {"code": code, "message": "Check it."}).status_code == 422
    with pytest.raises(AssertionError, match="body-schema"):
        answer(method, path, 422, {"code": code, "message": 7})


def test_the_disabled_session_503_passes_only_where_a_case_allows_it(answer):
    login = ("post", "/api/auth/login", 503)
    assert answer(*login, SESSION_OFF, allow_disabled_session_503=True).status_code == 503
    with pytest.raises(AssertionError, match="server-error"):
        answer(*login, SESSION_OFF)


def test_another_503_fails_where_the_disabled_session_is_allowed(answer):
    with pytest.raises(AssertionError, match="server-error"):
        answer(
            "post",
            "/api/auth/login",
            503,
            {"code": "database_unavailable"},
            allow_disabled_session_503=True,
        )
