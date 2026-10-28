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
from tests.contract_conformance._metrics_units_cases import MISSING_ISSUES, OPERATIONS, _disposable_target, catalogue_admin_fixture, known_conditions  # noqa: F401

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS])
def test_metrics_units(operation, series_study, catalogue_admin, authed_client, ids):
    client = authed_client(series_study, catalogue_admin)
    with Session(series_study.engine) as db:
        code = db.get(MeasurementType, series_study.catalogue["metric_id"]).code
    identifiers = ids(series_study)
    identifiers["code"] = (code, "contract_nonexistent_metric")
    headers = authorized_headers(catalogue_admin)
    missing_ids = {name: pair[1] for name, pair in identifiers.items()}

    known = known_conditions(series_study, missing_ids)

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


@pytest.mark.xfail(strict=True, reason="contract-conformance server-error: create maximum exceeds numeric column; #1690")
def test_pin_create_maximum_overflow(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "POST /api/metrics")
    with Session(series_study.engine) as db:
        assert db.query(MeasurementType).filter_by(code="contract_maximum_overflow").first() is None
    check_case(operation.Case(body={"display_name": "Contract maximum overflow", "validation_max": 1000000000},
                              media_type="application/json", headers=authorized_headers(catalogue_admin)),
               authed_client(series_study, catalogue_admin))


@pytest.mark.xfail(strict=True, reason="contract-conformance server-error: update maximum exceeds numeric column; #1690")
def test_pin_update_maximum_overflow(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "PUT /api/metrics/{code}")
    name, value = _disposable_target(series_study, operation)
    check_case(operation.Case(path_parameters={name: value}, body={"validation_max": 1000000000},
                              media_type="application/json", headers=authorized_headers(catalogue_admin)),
               authed_client(series_study, catalogue_admin))


@pytest.mark.xfail(strict=True, reason="contract-conformance server-error: update minimum exceeds numeric column; #1690")
def test_pin_update_minimum_overflow(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "PUT /api/metrics/{code}")
    name, value = _disposable_target(series_study, operation)
    check_case(operation.Case(path_parameters={name: value}, body={"validation_min": 1000000000},
                              media_type="application/json", headers=authorized_headers(catalogue_admin)),
               authed_client(series_study, catalogue_admin))


@pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: create missing submetric detail is string; #1699")
def test_pin_create_missing_submetric(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "POST /api/metrics")
    with Session(series_study.engine) as db:
        assert db.query(MeasurementType).filter_by(code="contract_absent_submetric", is_active=True).first() is None
        assert db.query(MeasurementType).filter_by(code="contract_submetric_parent").first() is None
    check_case(operation.Case(body={"display_name": "Contract submetric parent",
                              "sub_metrics": [{"code": "contract_absent_submetric"}]},
                              media_type="application/json", headers=authorized_headers(catalogue_admin)),
               authed_client(series_study, catalogue_admin))


@pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: update missing submetric detail is string; #1699")
def test_pin_update_missing_submetric(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "PUT /api/metrics/{code}")
    name, value = _disposable_target(series_study, operation)
    with Session(series_study.engine) as db:
        assert db.query(MeasurementType).filter_by(code="contract_absent_submetric", is_active=True).first() is None
    check_case(operation.Case(path_parameters={name: value},
                              body={"sub_metrics": [{"code": "contract_absent_submetric"}]},
                              media_type="application/json", headers=authorized_headers(catalogue_admin)),
               authed_client(series_study, catalogue_admin))


@pytest.mark.xfail(strict=True, reason="contract-conformance server-error: metric display name contains NUL; #1690")
def test_pin_create_nul_name(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "POST /api/metrics")
    with Session(series_study.engine) as db:
        assert db.query(MeasurementType).filter_by(code="contract_nul_name").first() is None
    check_case(operation.Case(body={"display_name": "Contract NUL name\x00"},
                              media_type="application/json", headers=authorized_headers(catalogue_admin)),
               authed_client(series_study, catalogue_admin))


@pytest.mark.xfail(strict=True, reason="contract-conformance server-error: submetric lookup code contains NUL; #1701")
def test_pin_update_nul_submetric(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "PUT /api/metrics/{code}")
    name, value = _disposable_target(series_study, operation)
    check_case(operation.Case(path_parameters={name: value}, body={"sub_metrics": [{"code": "\x00"}]},
                              media_type="application/json", headers=authorized_headers(catalogue_admin)),
               authed_client(series_study, catalogue_admin))


@pytest.mark.xfail(strict=True, reason="contract-conformance server-error: metric assay type contains NUL; #1690")
def test_pin_create_nul_assay_type(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "POST /api/metrics")
    with Session(series_study.engine) as db:
        assert db.query(MeasurementType).filter_by(code="contract_nul_assay_assay_type_0").first() is None
    check_case(operation.Case(body={"display_name": "Contract NUL assay", "assay_type": "0\x00"},
                              media_type="application/json", headers=authorized_headers(catalogue_admin)),
               authed_client(series_study, catalogue_admin))


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: metric update malformed JSON 400; #1561")
def test_pin_update_malformed_json(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "PUT /api/metrics/{code}")
    name, value = _disposable_target(series_study, operation)
    check_case(operation.Case(path_parameters={name: value}, body=b"\x80", media_type="application/json",
                              headers=authorized_headers(catalogue_admin)),
               authed_client(series_study, catalogue_admin), invalid_body=True)


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: metric creation malformed JSON 400; #1561")
def test_pin_create_malformed_json(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "POST /api/metrics")
    check_case(operation.Case(body=b"\x80", media_type="application/json",
                              headers=authorized_headers(catalogue_admin)),
               authed_client(series_study, catalogue_admin), invalid_body=True)


@pytest.mark.xfail(strict=True, reason="contract-conformance accepts-invalid: boolean metric numeric field coerced; issue TBD")
@pytest.mark.parametrize("field", ["molar_mass", "wavelength"])
def test_pin_boolean_numeric_update(field, series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "PUT /api/metrics/{code}")
    name, value = _disposable_target(series_study, operation)
    check_case(operation.Case(path_parameters={name: value}, body={field: True},
                              media_type="application/json", headers=authorized_headers(catalogue_admin)),
               authed_client(series_study, catalogue_admin), invalid_body=True)
