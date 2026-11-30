"""Golden-contract coverage for the global organism catalogue."""

from uuid import uuid4

import pytest
from hypothesis import given
from sqlalchemy.orm import Session

from app.models.domain import Organism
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

OPERATIONS = operations(tag="organisms")


def _disposable_organism(study) -> str:
    identity = uuid4()
    with Session(study.engine) as db:
        target = Organism(
            code=f"contract_{identity.hex}",
            scientific_name=f"Contract organism {identity.hex}",
            ncbi_taxonomy_id=1_000_000_000 + identity.int % 1_000_000_000,
        )
        db.add(target)
        db.commit()
        return target.code


@pytest.mark.conformance_sweep
@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS])
def test_organisms(operation, series_study, catalogue_admin, authed_client, ids):
    client = authed_client(series_study, catalogue_admin)
    identifiers = ids(series_study)
    identifiers["organism_code"] = ("escherichia_coli", "contract_nonexistent_organism")
    headers = authorized_headers(catalogue_admin)

    def prepare(case, client):
        if operation.method.upper() == "PATCH":
            case.path_parameters["organism_code"] = _disposable_organism(series_study)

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
