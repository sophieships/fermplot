"""Catalogue case setup and precise conditions for pinned metric and unit defects."""

from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType, Unit
from tests.contract_conformance._harness import operation_key, operations
from tests.factories.platform_admins import create_platform_admin


def missing_catalogue(case, response, missing_ids):
    if response.status_code != 404:
        return False
    detail = response.json().get("detail")
    if case.operation.path == "/api/metric-types/selected":
        return (case.query or {}).get("ids") == [missing_ids["metric_id"]] and detail == {
            "code": "metric_not_found"
        }
    if case.operation.path.startswith("/api/units/"):
        return case.path_parameters.get("unit_id") == missing_ids["unit_id"] and detail == {
            "code": "unit_not_found"
        }
    if "metric_id" in (case.path_parameters or {}):
        return case.path_parameters["metric_id"] == missing_ids["metric_id"] and detail == {
            "code": "metric_not_found"
        }
    if "code" in (case.path_parameters or {}):
        return case.path_parameters["code"] == missing_ids["code"] and detail == {
            "code": "metric_not_found"
        }
    return False


def missing_target(series_study, missing_ids):
    """Accept a 404 only for a request that names a missing catalogue row."""

    def not_found(case, response):
        if missing_catalogue(case, response, missing_ids):
            return True
        if operation_key(case.operation) != "PUT /api/units/{unit_id}":
            return False
        reference = case.body.get("base_unit_id") if isinstance(case.body, dict) else None
        if not reference or response.json() != {"detail": {"code": "base_unit_not_found"}}:
            return False
        with Session(series_study.engine) as db:
            return db.get(Unit, reference) is None

    return not_found


def known_conditions():
    """The pinned server errors this lane still excuses."""

    def numeric_overflow(case, response):
        return (
            operation_key(case.operation) in {"POST /api/metrics", "PUT /api/metrics/{code}"}
            and response.status_code == 500
            and response.text == "Internal Server Error"
            and isinstance(case.body, dict)
            and any(
                isinstance(case.body.get(field), (int, float))
                and abs(case.body[field]) >= 1000000000
                for field in ("validation_min", "validation_max")
            )
        )

    return (
        ("server-error", numeric_overflow),
        ("undeclared-status", numeric_overflow),
    )


def _disposable_target(study, operation):
    """Create a catalogue row independent of the study's scientific references."""
    with Session(study.engine) as db:
        if operation.path.startswith("/api/units/"):
            target = Unit(
                id=uuid4(),
                symbol=f"cc-{uuid4().hex[:16]}",
                name="Contract unit",
                unit_type="concentration",
            )
            db.add(target)
            db.commit()
            return "unit_id", str(target.id)
        target = MeasurementType(
            id=uuid4(),
            code=f"contract_{uuid4().hex}",
            name="Contract metric",
            data_type="numeric",
            is_active=True,
            is_reviewed=False,
            current_version=1,
        )
        db.add(target)
        db.commit()
        return (
            ("metric_id", str(target.id))
            if "metric_id" in operation.path
            else ("code", target.code)
        )


@pytest.fixture(name="catalogue_admin")
def catalogue_admin_fixture(series_study):
    """Persist the authority used by global catalogue writes."""
    with Session(series_study.engine) as db:
        actor = create_platform_admin(db, f"contract-catalogue-{uuid4().hex}")
        db.commit()
    return actor


OPERATIONS = operations(tag="metrics") + operations(tag="units")
