"""A code a route declares its own 422 detail for conforms only with that detail's fields."""

import json

import pytest
import requests
import schemathesis
from schemathesis.core.failures import FailureGroup
from schemathesis.core.transport import Response
from schemathesis.specs.openapi import checks

from app.main import app

pytestmark = pytest.mark.core

SPLIT = schemathesis.openapi.from_dict(app.openapi())["/api/source-files/{source_file_id}/split"][
    "POST"
]


def _validate_split_422(detail: object) -> None:
    case = SPLIT.Case(path_parameters={"source_file_id": "0"}, body={})
    request = requests.Request("POST", "http://testserver/api/source-files/0/split").prepare()
    body = json.dumps({"detail": detail}).encode()
    response = Response(422, {"content-type": ["application/json"]}, body, request, 0.0, True)
    case.validate_response(response, checks=[checks.response_schema_conformance])


@pytest.mark.parametrize(
    "detail",
    [
        {"code": "source_file_split_rows_exceeded"},
        {"code": "source_file_split_rows_exceeded", "found": 101, "limit": "bogus"},
        {"code": "nul_character"},
        {"code": "layout_profile_invalid", "message": "The profile is invalid", "problems": "bad"},
    ],
    ids=["no_bounds", "limit_not_integer", "nul_without_location", "problems_not_a_list"],
)
def test_a_declared_code_without_its_fields_violates_the_split_422(detail):
    with pytest.raises(FailureGroup, match="violates schema"):
        _validate_split_422(detail)


@pytest.mark.parametrize(
    "detail",
    [
        {
            "code": "source_file_split_rows_exceeded",
            "message": "A split has at most 100 rows",
            "found": 101,
            "limit": 100,
        },
        {"code": "upload_destination_requires_new_run", "message": "Name a new run"},
        {"code": "nul_character", "location": ["body", "rows", 0, "name"]},
        {"code": "layout_profile_invalid", "message": "The profile is invalid"},
        {
            "code": "layout_profile_invalid",
            "message": "The profile is invalid",
            "problems": [{"loc": "columns.0", "message": "Field required"}],
            "problem_count": 1,
        },
    ],
    ids=["declared_code", "undeclared_code", "nul", "layout_message", "layout_problems"],
)
def test_a_coded_refusal_with_the_fields_its_code_declares_conforms_to_the_split_422(detail):
    _validate_split_422(detail)
