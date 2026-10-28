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
    registered,
    settings,
)
from tests.factories.platform_admins import create_platform_admin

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
            target = Unit(id=uuid4(), symbol=f"cc-{uuid4().hex}", name="Contract unit",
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

    def prepare(case, client):
        if operation.method.upper() in {"PUT", "DELETE", "POST"} and operation.path_parameters:
            name, value = _disposable_target(series_study, operation)
            case.path_parameters[name] = value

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
