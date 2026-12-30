"""Golden-contract coverage for the global metric and unit catalogues."""

import pytest
from hypothesis import given
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType
from tests.contract_conformance._harness import (
    authorized_headers,
    cases,
    check_case,
    missing_refusals,
    operation_key,
    refusal,
    registered,
    send,
    settings,
)
from tests.contract_conformance._metrics_units_cases import (  # noqa: F401
    OPERATIONS,
    _disposable_target,
    catalogue_admin_fixture,
    known_conditions,
    missing_target,
)

pytestmark = pytest.mark.integration


@pytest.mark.conformance_sweep
@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS])
def test_metrics_units(operation, series_study, catalogue_admin, authed_client, ids):
    client = authed_client(series_study, catalogue_admin)
    with Session(series_study.engine) as db:
        code = db.get_one(MeasurementType, series_study.catalogue["metric_id"]).code
    identifiers = ids(series_study)
    identifiers["code"] = (code, "contract_nonexistent_metric")
    headers = authorized_headers(catalogue_admin)
    missing_ids = {name: pair[1] for name, pair in identifiers.items()}

    known = known_conditions()
    not_found = missing_target(series_study, missing_ids)

    def prepare(case, client):
        if operation.method.upper() in {"PUT", "DELETE", "POST"} and operation.path_parameters:
            name, value = _disposable_target(series_study, operation)
            case.path_parameters[name] = value

    @settings
    @given(case=cases(operation, identifiers, headers=headers))
    def valid(case):
        if operation.path == "/api/metric-types/selected":
            case.query = {**(case.query or {}), "ids": [str(series_study.catalogue["metric_id"])]}
        check_case(case, client, prepare=prepare, known=known, not_found=not_found)

    @settings
    @given(case=cases(operation, identifiers, missing=True, headers=headers))
    def missing(case):
        if operation.path == "/api/metric-types/selected":
            case.query = {**(case.query or {}), "ids": [missing_ids["metric_id"]]}
        check_case(case, client, known=known, not_found=not_found)

    @settings
    @given(case=cases(operation, identifiers, invalid_body=True, headers=headers))
    def invalid(case):
        check_case(
            case, client, invalid_body=True, prepare=prepare, known=known, not_found=not_found
        )

    valid()
    if operation.path_parameters or operation.path == "/api/metric-types/selected":
        missing()
    if any(body.is_negatable for body in operation.body):
        invalid()


UNKNOWN = "00000000-0000-0000-0000-000000000001"
METRIC = "PUT /api/metrics/{code}"
UNIT = "PUT /api/units/{unit_id}"


@pytest.fixture
def catalogue_requests(series_study, catalogue_admin, authed_client):
    """Return the client, its headers, and a disposable metric code and unit id."""
    rows = {}
    for key in (METRIC, UNIT):
        operation = next(op for op in OPERATIONS if operation_key(op) == key)
        name, value = _disposable_target(series_study, operation)
        rows[name] = value
    client = authed_client(series_study, catalogue_admin)
    return client, authorized_headers(catalogue_admin), rows


def test_catalogue_requests_for_a_missing_row_answer_not_found(catalogue_requests):
    client, headers, rows = catalogue_requests
    addressed = [operation for operation in OPERATIONS if operation.path_parameters]
    bodies = {
        METRIC: {},
        UNIT: {"conversion_offset": 0},
        "PUT /api/metric-types/{metric_id}/quality-rules": {"quality_rules": []},
    }

    answers = missing_refusals(client, headers, addressed, {}, bodies)
    selected = send(client, headers, "GET /api/metric-types/selected", query={"ids": [UNKNOWN]})
    answers["selected", "metric_id"] = refusal(selected)

    assert answers == {
        (key, name): (404, "unit_not_found" if name == "unit_id" else "metric_not_found")
        for key, name in answers
    }


OVERFLOW = 1_000_000_000
REFUSALS = [
    ("POST /api/metrics", {"display_name": ""}, (422, "metric_code_empty")),
    (
        "POST /api/metrics",
        {"display_name": "Contract absent unit", "default_unit_id": UNKNOWN},
        (422, "metric_default_unit_unknown"),
    ),
    (METRIC, {"default_unit_id": UNKNOWN}, (422, "metric_default_unit_unknown")),
    (UNIT, {"base_unit_id": UNKNOWN}, (404, "base_unit_not_found")),
]
LONG_METHOD = {
    "display_name": "",
    "basis": "00000",
    "method": "000000000",
    "wavelength": 4.039784372389151e213,
}


def test_catalogue_refusals_conform(catalogue_requests):
    client, headers, rows = catalogue_requests
    for key, body, expected in REFUSALS:
        response = send(client, headers, key, path=rows, body=body)
        assert refusal(response) == expected, (key, body)
    itself = {"base_unit_id": rows["unit_id"], "conversion_factor": 1}
    assert refusal(send(client, headers, UNIT, path=rows, body=itself)) == (
        422,
        "unit_base_is_self",
    )
    for change in (
        {"alternative_names": None},
        {"display_name": None},
        {"is_timeseries": None},
        {"validation_min": OVERFLOW},
        {"validation_max": OVERFLOW},
        {"sub_metrics": [{"code": "contract_absent_submetric"}]},
    ):
        assert send(client, headers, METRIC, path=rows, body=change).status_code == 422, change
        created = {"display_name": "Contract refused metric", **change}
        assert send(client, headers, "POST /api/metrics", body=created).status_code == 422, change
    unlisted = send(client, headers, "GET /api/metrics", query={"quantity_kind": ["unknown"]})
    assert unlisted.status_code == 422

    too_long = send(client, headers, "POST /api/metrics", body=LONG_METHOD)
    assert too_long.json() == {"detail": {"code": "metric_code_too_long", "limit": 50}}
    longest = {**LONG_METHOD, "method": "0000000"}
    created = send(client, headers, "POST /api/metrics", body=longest)
    assert created.status_code == 201, created.text
    assert created.json()["code"] == "method_0000000_basis_00000_wavelength_4_03978e_213"
    repeated = send(client, headers, "POST /api/metrics", body=longest)
    assert refusal(repeated) == (409, "metric_code_taken")


def test_a_metric_update_keeps_the_fields_it_does_not_name(catalogue_requests):
    client, headers, rows = catalogue_requests
    names = {"alternative_names": ["Alias"], "is_timeseries": False}
    for change in (names, {"description": "Updated"}):
        response = send(client, headers, METRIC, path=rows, body=change)
        assert response.status_code == 200, response.text
    assert {name: response.json()[name] for name in names} == names
    kinds = {"quantity_kind": ["concentration", "optical_density"], "species": "biomass"}
    assert send(client, headers, "GET /api/metrics", query=kinds).status_code == 200
