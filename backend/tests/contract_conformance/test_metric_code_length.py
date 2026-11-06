"""Metric creation refuses codes over the catalogue's storage limit."""

import pytest
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType
from tests.contract_conformance._harness import authorized_headers, check_case, operation_key
from tests.contract_conformance._metrics_units_cases import (
    OPERATIONS,
    catalogue_admin_fixture,  # noqa: F401
)

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("method, expected_status", [("000000000", 422), ("0000000", 201)])
def test_pin_metric_code_length(method, expected_status, series_study, catalogue_admin, authed_client):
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
                "wavelength": 4.039784372389151e+213,
            },
            media_type="application/json",
            headers=authorized_headers(catalogue_admin),
        ),
        authed_client(series_study, catalogue_admin),
    )

    assert response.status_code == expected_status, response.text
    if expected_status == 422:
        assert response.json() == {
            "detail": {"code": "metric_code_too_long", "limit": 50, "loc": ["body", "wavelength"]}
        }
        code = "method_000000000_basis_00000_wavelength_4_03978e_213"
        with Session(series_study.engine) as db:
            assert db.query(MeasurementType).filter_by(code=code).first() is None
    else:
        assert response.json()["code"] == "method_0000000_basis_00000_wavelength_4_03978e_213"
        with Session(series_study.engine) as db:
            metric = db.query(MeasurementType).filter_by(id=response.json()["id"]).one()
            assert metric.code == "method_0000000_basis_00000_wavelength_4_03978e_213"
