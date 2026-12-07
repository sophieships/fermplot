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

SCHEMA = schemathesis.openapi.from_dict(app.openapi())
SPLIT = "/api/source-files/{source_file_id}/split"


def _validate_422(path: str, method: str, detail: object) -> None:
    operation = SCHEMA[path][method]
    path_parameters = {parameter.name: "0" for parameter in operation.path_parameters}
    case = operation.Case(path_parameters=path_parameters, body={})
    request = requests.Request(
        method, f"http://testserver{path.format(**path_parameters)}"
    ).prepare()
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
        _validate_422(SPLIT, "POST", detail)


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
    _validate_422(SPLIT, "POST", detail)


@pytest.mark.parametrize(
    ("path", "method", "detail"),
    [
        (
            "/api/units/{unit_id}",
            "PUT",
            {"code": "gas_catalog_invalid", "units": ["SL/min 20°C 1 atm"]},
        ),
        (
            "/api/metrics",
            "POST",
            {"code": "metric_gas_flow_unit_not_molar", "field": "default_unit_id"},
        ),
        (
            "/api/metrics/{code}",
            "PUT",
            {"code": "metric_gas_flow_unit_not_molar", "field": "default_unit_id"},
        ),
    ],
    ids=["edit-unit", "create-metric", "edit-metric"],
)
def test_gas_catalog_refusals_require_context_in_the_422(path, method, detail):
    _validate_422(path, method, detail)
    with pytest.raises(FailureGroup, match="violates schema"):
        _validate_422(path, method, {"code": detail["code"]})


@pytest.mark.parametrize(
    "detail",
    [
        {
            "code": "analysis_plan_response_limit_invalid",
            "response_id": "response",
            "message": "Enter at least one bound.",
        },
        {
            "code": "analysis_plan_retired_response_declaration",
            "response_id": "response",
            "path": "/document/response_limits/0",
            "message": "The response is retired.",
        },
    ],
)
def test_plan_declaration_refusals_require_context_in_the_422(detail):
    path = "/api/experiments/{experiment_id}/analysis-plan"
    _validate_422(path, "PUT", detail)
    with pytest.raises(FailureGroup, match="violates schema"):
        _validate_422(path, "PUT", {"code": detail["code"]})
