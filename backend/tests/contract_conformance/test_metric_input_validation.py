"""Golden-contract pins for metric values and sub-metric inputs."""

import pytest
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType
from tests.contract_conformance._harness import (
    assert_nul_refused,
    authorized_headers,
    check_case,
    operation_key,
)
from tests.contract_conformance._metrics_units_cases import (
    OPERATIONS,
    _disposable_target,
    catalogue_admin_fixture,  # noqa: F401
)

pytestmark = pytest.mark.integration


def test_pin_create_numeric_overflow(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "POST /api/metrics")
    with Session(series_study.engine) as db:
        assert db.query(MeasurementType).filter_by(code="contract_numeric_overflow").first() is None
    check_case(
        operation.Case(
            body={"display_name": "Contract numeric overflow", "validation_min": 1000000000},
            media_type="application/json",
            headers=authorized_headers(catalogue_admin),
        ),
        authed_client(series_study, catalogue_admin),
    )


def test_pin_create_maximum_overflow(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "POST /api/metrics")
    with Session(series_study.engine) as db:
        assert db.query(MeasurementType).filter_by(code="contract_maximum_overflow").first() is None
    check_case(
        operation.Case(
            body={"display_name": "Contract maximum overflow", "validation_max": 1000000000},
            media_type="application/json",
            headers=authorized_headers(catalogue_admin),
        ),
        authed_client(series_study, catalogue_admin),
    )


def test_pin_update_maximum_overflow(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "PUT /api/metrics/{code}")
    name, value = _disposable_target(series_study, operation)
    check_case(
        operation.Case(
            path_parameters={name: value},
            body={"validation_max": 1000000000},
            media_type="application/json",
            headers=authorized_headers(catalogue_admin),
        ),
        authed_client(series_study, catalogue_admin),
    )


def test_pin_update_minimum_overflow(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "PUT /api/metrics/{code}")
    name, value = _disposable_target(series_study, operation)
    check_case(
        operation.Case(
            path_parameters={name: value},
            body={"validation_min": 1000000000},
            media_type="application/json",
            headers=authorized_headers(catalogue_admin),
        ),
        authed_client(series_study, catalogue_admin),
    )


def test_pin_create_missing_submetric(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "POST /api/metrics")
    with Session(series_study.engine) as db:
        assert (
            db.query(MeasurementType)
            .filter_by(code="contract_absent_submetric", is_active=True)
            .first()
            is None
        )
        assert db.query(MeasurementType).filter_by(code="contract_submetric_parent").first() is None
    check_case(
        operation.Case(
            body={
                "display_name": "Contract submetric parent",
                "sub_metrics": [{"code": "contract_absent_submetric"}],
            },
            media_type="application/json",
            headers=authorized_headers(catalogue_admin),
        ),
        authed_client(series_study, catalogue_admin),
    )


def test_pin_update_missing_submetric(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "PUT /api/metrics/{code}")
    name, value = _disposable_target(series_study, operation)
    with Session(series_study.engine) as db:
        assert (
            db.query(MeasurementType)
            .filter_by(code="contract_absent_submetric", is_active=True)
            .first()
            is None
        )
    check_case(
        operation.Case(
            path_parameters={name: value},
            body={"sub_metrics": [{"code": "contract_absent_submetric"}]},
            media_type="application/json",
            headers=authorized_headers(catalogue_admin),
        ),
        authed_client(series_study, catalogue_admin),
    )


@pytest.mark.parametrize(
    "field,body",
    [
        ("display_name", {"display_name": "Contract NUL name\x00"}),
        ("assay_type", {"display_name": "Contract NUL assay", "assay_type": "0\x00"}),
        ("basis", {"display_name": "Contract NUL basis", "basis": "0\x00"}),
    ],
    ids=["name", "assay-type", "basis"],
)
def test_pin_create_nul_text(field, body, series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "POST /api/metrics")
    response = check_case(
        operation.Case(
            body=body, media_type="application/json", headers=authorized_headers(catalogue_admin)
        ),
        authed_client(series_study, catalogue_admin),
    )
    assert_nul_refused(response, "body", field)


def test_pin_update_nul_submetric(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "PUT /api/metrics/{code}")
    name, value = _disposable_target(series_study, operation)
    response = check_case(
        operation.Case(
            path_parameters={name: value},
            body={"sub_metrics": [{"code": "\x00"}]},
            media_type="application/json",
            headers=authorized_headers(catalogue_admin),
        ),
        authed_client(series_study, catalogue_admin),
    )
    assert_nul_refused(response, "body", "sub_metrics", 0, "code")


@pytest.mark.parametrize("field", ["wavelength", "validation_min"])
def test_pin_boolean_numeric_update(field, series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == "PUT /api/metrics/{code}")
    name, value = _disposable_target(series_study, operation)
    response = check_case(
        operation.Case(
            path_parameters={name: value},
            body={field: True},
            media_type="application/json",
            headers=authorized_headers(catalogue_admin),
        ),
        authed_client(series_study, catalogue_admin),
        invalid_body=True,
    )
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", field]


@pytest.mark.parametrize("method, expected_status", [("000000000", 422), ("0000000", 201)])
def test_pin_metric_code_length(
    method, expected_status, series_study, catalogue_admin, authed_client
):
    operation = next(op for op in OPERATIONS if operation_key(op) == "POST /api/metrics")
    response = check_case(
        operation.Case(
            body={
                "display_name": "",
                "alternative_names": [],
                "assay_type": "",
                "basis": "00000",
                "default_unit_id": None,
                "description": None,
                "is_timeseries": False,
                "measurement_category": None,
                "method": method,
                "wavelength": 4.039784372389151e213,
            },
            media_type="application/json",
            headers=authorized_headers(catalogue_admin),
        ),
        authed_client(series_study, catalogue_admin),
    )

    assert response.status_code == expected_status, response.text
    if expected_status == 422:
        assert response.json() == {"detail": {"code": "metric_code_too_long", "limit": 50}}
        code = "method_000000000_basis_00000_wavelength_4_03978e_213"
        with Session(series_study.engine) as db:
            assert db.query(MeasurementType).filter_by(code=code).first() is None
    else:
        assert response.json()["code"] == "method_0000000_basis_00000_wavelength_4_03978e_213"
        with Session(series_study.engine) as db:
            metric = db.query(MeasurementType).filter_by(id=response.json()["id"]).one()
            assert metric.code == "method_0000000_basis_00000_wavelength_4_03978e_213"
