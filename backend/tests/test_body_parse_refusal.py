"""Every operation that takes a request body answers one that does not parse with its declared 400."""

import pytest
import schemathesis
from fastapi.testclient import TestClient
from schemathesis.specs.openapi import checks

from app.main import app

pytestmark = pytest.mark.core

SCHEMA = schemathesis.openapi.from_dict(app.openapi())
CHECKS = [
    checks.status_code_conformance,
    checks.content_type_conformance,
    checks.response_schema_conformance,
]
CONTENT_TYPES = {
    "application/json": "application/json",
    "multipart/form-data": "multipart/form-data; boundary=fermplot",
}


OPERATIONS = [
    (operation, body.media_type)
    for operation in (result.ok() for result in SCHEMA.get_all_operations())
    for body in operation.body
    # Any bytes parse as a URL-encoded form.
    if body.media_type != "application/x-www-form-urlencoded"
]


def _answer(operation, media_type, content_type):
    path_parameters = {parameter.name: "0" for parameter in operation.path_parameters}
    case = operation.Case(path_parameters=path_parameters, body=b"\x80", media_type=media_type)
    response = TestClient(app).request(
        operation.method.upper(),
        operation.path.format(**path_parameters),
        content=b"\x80",
        headers={"content-type": content_type},
    )
    return case, response


@pytest.mark.parametrize(
    "operation,media_type",
    [
        pytest.param(operation, media_type, id=f"{operation.method.upper()} {operation.path}")
        for operation, media_type in OPERATIONS
    ],
)
def test_an_unparseable_body_answers_the_declared_400(operation, media_type):
    case, response = _answer(operation, media_type, CONTENT_TYPES[media_type])

    assert response.status_code == 400, response.text
    case.validate_response(response, checks=CHECKS)


@pytest.mark.parametrize(
    "operation,media_type",
    [
        pytest.param(operation, media_type, id=f"{operation.method.upper()} {operation.path}")
        for operation, media_type in OPERATIONS
        if media_type == "multipart/form-data"
    ],
)
def test_a_multipart_body_without_a_boundary_answers_the_declared_400(operation, media_type):
    case, response = _answer(operation, media_type, "multipart/form-data")

    assert response.status_code == 400, response.text
    case.validate_response(response, checks=CHECKS)
