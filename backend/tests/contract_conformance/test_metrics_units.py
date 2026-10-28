"""Golden-contract coverage for the global metric and unit catalogues."""

from uuid import uuid4

import pytest
from hypothesis import given
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType, Unit
from tests.contract_conformance._harness import (
    authorized_headers,
    cases,
    check_case,
    operations,
    operation_key,
    registered,
    settings,
)
from tests.factories.platform_admins import create_platform_admin
from tests.contract_conformance._metrics_units_cases import KNOWN, missing_catalogue

pytestmark = pytest.mark.integration
OPERATIONS = operations(tag="metrics") + operations(tag="units")


@pytest.fixture
def catalogue_admin(series_study):
    """Persist the authority used by global catalogue writes."""
    with Session(series_study.engine) as db:
        actor = create_platform_admin(db, f"contract-catalogue-{uuid4().hex}")
        db.commit()
    return actor


def _disposable_target(study, operation):
    """Create a catalogue row independent of the study's scientific references."""
    with Session(study.engine) as db:
        if operation.path.startswith("/api/units/"):
            target = Unit(id=uuid4(), symbol=f"cc-{uuid4().hex[:16]}", name="Contract unit",
                          unit_type="concentration")
            db.add(target)
            db.commit()
            return "unit_id", str(target.id)
        target = MeasurementType(id=uuid4(), code=f"contract_{uuid4().hex}",
                                 name="Contract metric", data_type="numeric",
                                 is_active=True, is_reviewed=False, current_version=1)
        db.add(target)
        db.commit()
        return ("metric_id", str(target.id)) if "metric_id" in operation.path else ("code", target.code)


@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS])
def test_metrics_units(operation, series_study, catalogue_admin, authed_client, ids):
    client = authed_client(series_study, catalogue_admin)
    with Session(series_study.engine) as db:
        code = db.get(MeasurementType, series_study.catalogue["metric_id"]).code
    identifiers = ids(series_study)
    identifiers["code"] = (code, "contract_nonexistent_metric")
    headers = authorized_headers(catalogue_admin)
    missing_ids = {name: pair[1] for name, pair in identifiers.items()}

    def known_missing(case, response):
        return missing_catalogue(case, response, missing_ids)

    def missing_unit_reference(case, response):
        if not isinstance(case.body, dict):
            return False
        key = operation_key(case.operation)
        if key == "PUT /api/metrics/{code}" and response.status_code == 409:
            field = "default_unit_id"
            expected = {"detail": "Concurrent metric update detected; please retry"}
        elif key == "PUT /api/units/{unit_id}" and response.status_code == 404:
            field = "base_unit_id"
            expected = {"detail": {"code": "base_unit_not_found"}}
        else:
            return False
        reference = case.body.get(field)
        if not reference or response.json() != expected:
            return False
        with Session(series_study.engine) as db:
            return db.get(Unit, reference) is None

    def duplicate_metric(case, response):
        if operation_key(case.operation) != "POST /api/metrics" or response.status_code != 409:
            return False
        detail = response.json().get("detail", "")
        prefix, suffix = "Metric with code '", "' already exists"
        if not detail.startswith(prefix) or not detail.endswith(suffix):
            return False
        with Session(series_study.engine) as db:
            return db.query(MeasurementType).filter_by(code=detail[len(prefix):-len(suffix)]).first() is not None

    def null_display_name(case, response):
        return (operation_key(case.operation) == "PUT /api/metrics/{code}" and response.status_code == 409
                and isinstance(case.body, dict) and any(field in case.body and case.body[field] is None
                        for field in ("display_name", "is_timeseries"))
                and response.json() == {"detail": "Concurrent metric update detected; please retry"})

    def create_missing_unit(case, response):
        if (operation_key(case.operation) != "POST /api/metrics" or response.status_code != 409
                or not isinstance(case.body, dict) or not case.body.get("default_unit_id")):
            return False
        detail = response.json().get("detail", "")
        prefix, suffix = "Metric with code '", "' already exists"
        if not detail.startswith(prefix) or not detail.endswith(suffix):
            return False
        with Session(series_study.engine) as db:
            return (db.get(Unit, case.body["default_unit_id"]) is None
                    and db.query(MeasurementType).filter_by(code=detail[len(prefix):-len(suffix)]).first() is None)

    def numeric_overflow(case, response):
        return (operation_key(case.operation) in {"POST /api/metrics", "PUT /api/metrics/{code}"}
                and response.status_code == 500
                and response.text == "Internal Server Error" and isinstance(case.body, dict)
                and any(isinstance(case.body.get(field), (int, float))
                        and abs(case.body[field]) >= 1000000000
                        for field in ("validation_min", "validation_max")))

    known = tuple((cls, known_missing if predicate is missing_catalogue else predicate)
                  for cls, predicate in KNOWN) + (("undeclared-status", missing_unit_reference),
                                                 ("undeclared-status", duplicate_metric),
                                                 ("undeclared-status", null_display_name),
                                                 ("undeclared-status", create_missing_unit),
                                                 ("server-error", numeric_overflow),
                                                 ("undeclared-status", numeric_overflow))

    def prepare(case, client):
        if operation.method.upper() in {"PUT", "DELETE", "POST"} and operation.path_parameters:
            name, value = _disposable_target(series_study, operation)
            case.path_parameters[name] = value

    @settings
    @given(case=cases(operation, identifiers, headers=headers))
    def valid(case):
        if operation.path == "/api/metric-types/selected":
            case.query = {**(case.query or {}), "ids": [str(series_study.catalogue["metric_id"])]}
        check_case(case, client, prepare=prepare, known=known)

    @settings
    @given(case=cases(operation, identifiers, missing=True, headers=headers))
    def missing(case):
        if operation.path == "/api/metric-types/selected":
            case.query = {**(case.query or {}), "ids": [missing_ids["metric_id"]]}
        check_case(case, client, known=known)

    @settings
    @given(case=cases(operation, identifiers, invalid_body=True, headers=headers))
    def invalid(case):
        check_case(case, client, invalid_body=True, prepare=prepare, known=known)

    valid()
    if operation.path_parameters or operation.path == "/api/metric-types/selected":
        missing()
    if any(body.is_negatable for body in operation.body):
        invalid()



MISSING_OPERATIONS = [op for op in OPERATIONS if op.path_parameters or op.path == "/api/metric-types/selected"]


MISSING_ISSUES = {'GET /api/metric-types/selected': 1608, 'GET /api/metric-types/{metric_id}/quality-rules': 1609, 'PUT /api/metric-types/{metric_id}/quality-rules': 1609, 'DELETE /api/metrics/{code}': 1610, 'GET /api/metrics/{code}': 1610, 'PUT /api/metrics/{code}': 1610, 'GET /api/metrics/{code}/history': 1610, 'POST /api/metrics/{code}/review': 1610, 'GET /api/units/{unit_id}': 1611, 'PUT /api/units/{unit_id}': 1611}


@pytest.mark.parametrize("operation", [registered(op, marks=pytest.mark.xfail(
    strict=True, reason=f"#{MISSING_ISSUES[operation_key(op)]}: undeclared catalogue 404"
)) for op in MISSING_OPERATIONS])
def test_pin_missing_catalogue(operation, series_study, catalogue_admin, authed_client):
    parameters = {parameter.name: "contract_nonexistent_metric" if parameter.name == "code"
                  else "00000000-0000-0000-0000-000000000001" for parameter in operation.path_parameters}
    kwargs = {"path_parameters": parameters, "headers": authorized_headers(catalogue_admin)}
    if operation.path == "/api/metric-types/selected":
        kwargs["query"] = {"ids": ["00000000-0000-0000-0000-000000000001"]}
    if operation.method.upper() == "PUT":
        kwargs.update(body={"quality_rules": []} if "metric-types" in operation.path
                      else {"conversion_offset": 0} if "units" in operation.path else {},
                      media_type="application/json")
    check_case(operation.Case(**kwargs), authed_client(series_study, catalogue_admin))


@pytest.mark.parametrize("operation", [registered(op, marks=pytest.mark.xfail(
    strict=True, reason="#1612: pagination exceeds bigint" if op.path == "/api/metrics"
    else "#1613: history pagination exceeds bigint"
)) for op in OPERATIONS
                                       if operation_key(op) in {"GET /api/metrics", "GET /api/metrics/{code}/history"}])
def test_pin_pagination_overflow(operation, series_study, catalogue_admin, authed_client):
    kwargs = {"headers": authorized_headers(catalogue_admin)}
    if operation.path.endswith("history"):
        kwargs.update(path_parameters={"code": "synthetic_artifact_titer"}, query={"page": 461168601842738792})
    else:
        kwargs["query"] = {"offset": 9223372036854775808}
    check_case(operation.Case(**kwargs), authed_client(series_study, catalogue_admin))


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: empty metric slug 400; #1614")
def test_pin_empty_metric_slug(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "POST /api/metrics")
    check_case(operation.Case(body={"display_name": ""}, media_type="application/json",
                              headers=authorized_headers(catalogue_admin)), authed_client(series_study, catalogue_admin))


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: malformed JSON 400; #1561")
def test_pin_malformed_json(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "POST /api/metrics/resolve")
    check_case(operation.Case(body=b"\x00" * 5, media_type="application/json",
                              headers=authorized_headers(catalogue_admin)), authed_client(series_study, catalogue_admin),
               invalid_body=True)


@pytest.mark.xfail(strict=True, reason="contract-conformance server-error: nullable alternative names cannot serialize; #1615")
def test_pin_nullable_names(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "PUT /api/metrics/{code}")
    name, value = _disposable_target(series_study, operation)
    check_case(operation.Case(path_parameters={name: value}, body={"alternative_names": None},
                              media_type="application/json", headers=authorized_headers(catalogue_admin)),
               authed_client(series_study, catalogue_admin))


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: quality rules malformed JSON 400; #1561")
def test_pin_quality_rules_malformed_json(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "PUT /api/metric-types/{metric_id}/quality-rules")
    name, value = _disposable_target(series_study, operation)
    check_case(operation.Case(path_parameters={name: value}, body=b"\x00" * 5, media_type="application/json",
                              headers=authorized_headers(catalogue_admin)), authed_client(series_study, catalogue_admin),
               invalid_body=True)


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: duplicate metric code 409; #1616")
def test_pin_duplicate_metric_code(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "POST /api/metrics")
    client = authed_client(series_study, catalogue_admin)
    headers = authorized_headers(catalogue_admin)
    response = client.post("/api/metrics", json={"display_name": "Contract duplicate metric"}, headers=headers)
    assert response.status_code == 201
    check_case(operation.Case(body={"display_name": "Contract duplicate metric"}, media_type="application/json",
                              headers=headers), client)


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: nonexistent metric default unit 409; #1616")
def test_pin_missing_default_unit(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "PUT /api/metrics/{code}")
    name, value = _disposable_target(series_study, operation)
    check_case(operation.Case(path_parameters={name: value}, body={"alternative_names": [],
                              "default_unit_id": "00000000-0000-0000-0000-000000000001"},
                              media_type="application/json", headers=authorized_headers(catalogue_admin)),
               authed_client(series_study, catalogue_admin))


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: nonexistent base unit 404; #1611")
def test_pin_missing_base_unit(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "PUT /api/units/{unit_id}")
    name, value = _disposable_target(series_study, operation)
    check_case(operation.Case(path_parameters={name: value},
                              body={"base_unit_id": "00000000-0000-0000-0000-000000000001"},
                              media_type="application/json", headers=authorized_headers(catalogue_admin)),
               authed_client(series_study, catalogue_admin))


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: null metric display name 409; #1616")
def test_pin_null_display_name(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "PUT /api/metrics/{code}")
    name, value = _disposable_target(series_study, operation)
    check_case(operation.Case(path_parameters={name: value}, body={"alternative_names": [], "display_name": None},
                              media_type="application/json", headers=authorized_headers(catalogue_admin)),
               authed_client(series_study, catalogue_admin))


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: unit malformed UTF8 400; #1561")
def test_pin_unit_malformed_utf8(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "PUT /api/units/{unit_id}")
    name, value = _disposable_target(series_study, operation)
    check_case(operation.Case(path_parameters={name: value}, body=b"\xff", media_type="application/json",
                              headers=authorized_headers(catalogue_admin)),
               authed_client(series_study, catalogue_admin), invalid_body=True)


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: missing unit reported as duplicate metric 409; #1616")
def test_pin_create_missing_unit(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "POST /api/metrics")
    with Session(series_study.engine) as db:
        assert db.query(MeasurementType).filter_by(code="contract_missing_unit_create").first() is None
        assert db.get(Unit, "00000000-0000-0000-0000-000000000001") is None
    check_case(operation.Case(body={"display_name": "Contract missing unit create",
                              "default_unit_id": "00000000-0000-0000-0000-000000000001"},
                              media_type="application/json", headers=authorized_headers(catalogue_admin)),
               authed_client(series_study, catalogue_admin))


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: null metric timeseries flag 409; #1616")
def test_pin_null_timeseries(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "PUT /api/metrics/{code}")
    name, value = _disposable_target(series_study, operation)
    check_case(operation.Case(path_parameters={name: value}, body={"is_timeseries": None},
                              media_type="application/json", headers=authorized_headers(catalogue_admin)),
               authed_client(series_study, catalogue_admin))


@pytest.mark.xfail(strict=True, reason="contract-conformance server-error: validation bound exceeds numeric column; #1690")
def test_pin_create_numeric_overflow(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "POST /api/metrics")
    with Session(series_study.engine) as db:
        assert db.query(MeasurementType).filter_by(code="contract_numeric_overflow").first() is None
    check_case(operation.Case(body={"display_name": "Contract numeric overflow", "validation_min": 1000000000},
                              media_type="application/json", headers=authorized_headers(catalogue_admin)),
               authed_client(series_study, catalogue_admin))


@pytest.mark.xfail(strict=True, reason="contract-conformance server-error: create maximum exceeds numeric column; issue TBD")
def test_pin_create_maximum_overflow(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "POST /api/metrics")
    with Session(series_study.engine) as db:
        assert db.query(MeasurementType).filter_by(code="contract_maximum_overflow").first() is None
    check_case(operation.Case(body={"display_name": "Contract maximum overflow", "validation_max": 1000000000},
                              media_type="application/json", headers=authorized_headers(catalogue_admin)),
               authed_client(series_study, catalogue_admin))


@pytest.mark.xfail(strict=True, reason="contract-conformance server-error: update maximum exceeds numeric column; issue TBD")
def test_pin_update_maximum_overflow(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "PUT /api/metrics/{code}")
    name, value = _disposable_target(series_study, operation)
    check_case(operation.Case(path_parameters={name: value}, body={"validation_max": 1000000000},
                              media_type="application/json", headers=authorized_headers(catalogue_admin)),
               authed_client(series_study, catalogue_admin))


@pytest.mark.xfail(strict=True, reason="contract-conformance server-error: update minimum exceeds numeric column; issue TBD")
def test_pin_update_minimum_overflow(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "PUT /api/metrics/{code}")
    name, value = _disposable_target(series_study, operation)
    check_case(operation.Case(path_parameters={name: value}, body={"validation_min": 1000000000},
                              media_type="application/json", headers=authorized_headers(catalogue_admin)),
               authed_client(series_study, catalogue_admin))
