"""Golden-contract coverage for the global species catalogue."""

from uuid import uuid4

import pytest
from hypothesis import given
from sqlalchemy.orm import Session

from app.models.domain import Species
from tests.contract_conformance._harness import (
    authorized_headers,
    cases,
    check_case,
    operations,
    registered,
    settings,
)
from tests.contract_conformance._metrics_units_cases import catalogue_admin_fixture  # noqa: F401

pytestmark = pytest.mark.integration

OPERATIONS = operations(tag="species")


def _disposable_species(study) -> str:
    identity = uuid4().hex
    with Session(study.engine) as db:
        target = Species(code=f"contract_{identity}", name=f"Contract species {identity}")
        db.add(target)
        db.commit()
        return target.code


@pytest.mark.conformance_sweep
@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS])
def test_species(operation, series_study, catalogue_admin, authed_client, ids):
    client = authed_client(series_study, catalogue_admin)
    identifiers = ids(series_study)
    identifiers["species_code"] = ("glucose", "contract_nonexistent_species")
    headers = authorized_headers(catalogue_admin)

    def prepare(case, client):
        if operation.method.upper() == "PATCH":
            case.path_parameters["species_code"] = _disposable_species(series_study)

    @settings
    @given(case=cases(operation, identifiers, headers=headers))
    def valid(case):
        check_case(case, client, prepare=prepare)

    @settings
    @given(case=cases(operation, identifiers, missing=True, headers=headers))
    def missing(case):
        check_case(case, client)

    @settings
    @given(case=cases(operation, identifiers, invalid_body=True, headers=headers))
    def invalid(case):
        check_case(case, client, invalid_body=True, prepare=prepare)

    valid()
    if operation.path_parameters:
        missing()
    if any(body.is_negatable for body in operation.body):
        invalid()


def test_pin_formula_without_kind(series_study, catalogue_admin, authed_client):
    operation = next(op for op in OPERATIONS if op.method.upper() == "PATCH")
    response = check_case(
        operation.Case(
            path_parameters={"species_code": _disposable_species(series_study)},
            body={"formula": "0", "formula_kind": None},
            media_type="application/json",
            headers=authorized_headers(catalogue_admin),
        ),
        authed_client(series_study, catalogue_admin),
    )
    assert response.status_code == 422
    assert response.json()["detail"][0]["msg"].endswith(
        "formula and formula_kind are given together"
    )
