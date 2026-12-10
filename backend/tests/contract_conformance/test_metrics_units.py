"""Golden-contract coverage for the global metric and unit catalogues."""

import pytest
from hypothesis import given
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType, Unit
from tests.contract_conformance._harness import (
    authorized_headers,
    cases,
    check_case,
    operation_key,
    registered,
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


MISSING_OPERATIONS = [
    op for op in OPERATIONS if op.path_parameters or op.path == "/api/metric-types/selected"
]


@pytest.mark.parametrize(
    "query, expected",
    [
        ({"quantity_kind": ["concentration", "optical_density"], "species": "biomass"}, 200),
        ({"quantity_kind": ["concentration", "unknown"]}, 422),
    ],
)
def test_metric_list_filter_contract(query, expected, series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "GET /api/metrics")
    case = operation.Case(query=query, headers=authorized_headers(catalogue_admin))
    response = check_case(case, authed_client(series_study, catalogue_admin))
    assert response.status_code == expected


@pytest.mark.parametrize("operation", [registered(op) for op in MISSING_OPERATIONS])
def test_pin_missing_catalogue(operation, series_study, catalogue_admin, authed_client):
    parameters = {
        parameter.name: "contract_nonexistent_metric"
        if parameter.name == "code"
        else "00000000-0000-0000-0000-000000000001"
        for parameter in operation.path_parameters
    }
    kwargs = {"path_parameters": parameters, "headers": authorized_headers(catalogue_admin)}
    if operation.path == "/api/metric-types/selected":
        kwargs["query"] = {"ids": ["00000000-0000-0000-0000-000000000001"]}
    if operation.method.upper() == "PUT":
        kwargs.update(
            body={"quality_rules": []}
            if "metric-types" in operation.path
            else {"conversion_offset": 0}
            if "units" in operation.path
            else {},
            media_type="application/json",
        )
    response = check_case(operation.Case(**kwargs), authed_client(series_study, catalogue_admin))
    code = "unit_not_found" if operation.path.startswith("/api/units/") else "metric_not_found"
    assert (response.status_code, response.json()) == (404, {"detail": {"code": code}})


@pytest.mark.parametrize(
    "operation",
    [
        registered(op)
        for op in OPERATIONS
        if operation_key(op) in {"GET /api/metrics", "GET /api/metrics/{code}/history"}
    ],
)
def test_pin_pagination_overflow(operation, series_study, catalogue_admin, authed_client):
    kwargs = {"headers": authorized_headers(catalogue_admin)}
    if operation.path.endswith("history"):
        kwargs.update(
            path_parameters={"code": "synthetic_artifact_titer"}, query={"page": 461168601842738792}
        )
    else:
        kwargs["query"] = {"offset": 9223372036854775808}
    response = check_case(operation.Case(**kwargs), authed_client(series_study, catalogue_admin))
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == [
        "query",
        "page" if operation.path.endswith("history") else "offset",
    ]


def test_pin_empty_metric_slug(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "POST /api/metrics")
    response = check_case(
        operation.Case(
            body={"display_name": ""},
            media_type="application/json",
            headers=authorized_headers(catalogue_admin),
        ),
        authed_client(series_study, catalogue_admin),
    )
    assert (response.status_code, response.json()) == (
        422,
        {"detail": {"code": "metric_code_empty"}},
    )


def test_pin_nullable_names(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "PUT /api/metrics/{code}")
    name, value = _disposable_target(series_study, operation)
    client = authed_client(series_study, catalogue_admin)
    headers = authorized_headers(catalogue_admin)
    response = check_case(
        operation.Case(
            path_parameters={name: value},
            body={"alternative_names": None},
            media_type="application/json",
            headers=headers,
        ),
        client,
    )
    assert response.status_code == 422
    response = client.put(
        f"/api/metrics/{value}",
        headers=headers,
        json={"alternative_names": ["Alias"], "is_timeseries": False},
    )
    assert response.status_code == 200, response.text
    response = client.put(f"/api/metrics/{value}", headers=headers, json={"description": "Updated"})
    assert response.status_code == 200, response.text
    assert response.json()["alternative_names"] == ["Alias"]
    assert response.json()["is_timeseries"] is False


UNKNOWN_DEFAULT_UNIT = {
    "detail": {"code": "metric_default_unit_unknown", "field": "default_unit_id"}
}


def test_pin_duplicate_metric_code(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "POST /api/metrics")
    client = authed_client(series_study, catalogue_admin)
    headers = authorized_headers(catalogue_admin)
    response = client.post(
        "/api/metrics", json={"display_name": "Contract duplicate metric"}, headers=headers
    )
    assert response.status_code == 201
    response = check_case(
        operation.Case(
            body={"display_name": "Contract duplicate metric"},
            media_type="application/json",
            headers=headers,
        ),
        client,
    )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "metric_code_taken"


def test_pin_missing_default_unit(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "PUT /api/metrics/{code}")
    name, value = _disposable_target(series_study, operation)
    response = check_case(
        operation.Case(
            path_parameters={name: value},
            body={
                "alternative_names": [],
                "default_unit_id": "00000000-0000-0000-0000-000000000001",
            },
            media_type="application/json",
            headers=authorized_headers(catalogue_admin),
        ),
        authed_client(series_study, catalogue_admin),
    )
    assert (response.status_code, response.json()) == (422, UNKNOWN_DEFAULT_UNIT)


def test_pin_missing_base_unit(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "PUT /api/units/{unit_id}")
    name, value = _disposable_target(series_study, operation)
    response = check_case(
        operation.Case(
            path_parameters={name: value},
            body={"base_unit_id": "00000000-0000-0000-0000-000000000001"},
            media_type="application/json",
            headers=authorized_headers(catalogue_admin),
        ),
        authed_client(series_study, catalogue_admin),
    )
    assert (response.status_code, response.json()) == (
        404,
        {"detail": {"code": "base_unit_not_found"}},
    )


def test_pin_self_base_unit(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "PUT /api/units/{unit_id}")
    name, value = _disposable_target(series_study, operation)
    response = check_case(
        operation.Case(
            path_parameters={name: value},
            body={"base_unit_id": value, "conversion_factor": 1},
            media_type="application/json",
            headers=authorized_headers(catalogue_admin),
        ),
        authed_client(series_study, catalogue_admin),
    )
    assert (response.status_code, response.json()) == (
        422,
        {
            "detail": {
                "code": "unit_base_is_self",
                "message": "A unit cannot use itself as its base unit.",
            }
        },
    )


def test_pin_null_display_name(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "PUT /api/metrics/{code}")
    name, value = _disposable_target(series_study, operation)
    check_case(
        operation.Case(
            path_parameters={name: value},
            body={"alternative_names": [], "display_name": None},
            media_type="application/json",
            headers=authorized_headers(catalogue_admin),
        ),
        authed_client(series_study, catalogue_admin),
    )


def test_pin_create_missing_unit(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "POST /api/metrics")
    with Session(series_study.engine) as db:
        assert (
            db.query(MeasurementType).filter_by(code="contract_missing_unit_create").first() is None
        )
        assert db.get(Unit, "00000000-0000-0000-0000-000000000001") is None
    response = check_case(
        operation.Case(
            body={
                "display_name": "Contract missing unit create",
                "default_unit_id": "00000000-0000-0000-0000-000000000001",
            },
            media_type="application/json",
            headers=authorized_headers(catalogue_admin),
        ),
        authed_client(series_study, catalogue_admin),
    )
    assert (response.status_code, response.json()) == (422, UNKNOWN_DEFAULT_UNIT)
    with Session(series_study.engine) as db:
        assert (
            db.query(MeasurementType).filter_by(code="contract_missing_unit_create").first() is None
        )


def test_pin_null_timeseries(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "PUT /api/metrics/{code}")
    name, value = _disposable_target(series_study, operation)
    check_case(
        operation.Case(
            path_parameters={name: value},
            body={"is_timeseries": None},
            media_type="application/json",
            headers=authorized_headers(catalogue_admin),
        ),
        authed_client(series_study, catalogue_admin),
    )
