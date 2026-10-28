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
        return ((case.query or {}).get("ids") == [missing_ids["metric_id"]]
                and detail == {"code": "metric_not_found"})
    if case.operation.path.startswith("/api/units/"):
        return (case.path_parameters.get("unit_id") == missing_ids["unit_id"]
                and detail == {"code": "unit_not_found"})
    if "metric_id" in (case.path_parameters or {}):
        return case.path_parameters["metric_id"] == missing_ids["metric_id"] and detail == f"Metric type with id '{case.path_parameters['metric_id']}' not found"
    if "code" in (case.path_parameters or {}):
        return case.path_parameters["code"] == missing_ids["code"] and detail == f"Metric with code '{case.path_parameters['code']}' not found"
    return False


def _pagination_overflow(case, response):
    if response.status_code != 500 or response.text != "Internal Server Error":
        return False
    query = case.query or {}
    if operation_key(case.operation) == "GET /api/metrics":
        return int(query.get("offset", 0)) > 9223372036854775807
    if operation_key(case.operation) == "GET /api/metrics/{code}/history":
        return (int(query.get("page", 1)) - 1) * int(query.get("page_size", 20)) > 9223372036854775807
    return False


def _empty_slug(case, response):
    return (operation_key(case.operation) == "POST /api/metrics" and response.status_code == 400
            and response.json() == {"detail": "Cannot generate metric code: display_name produced an empty slug"})


def _malformed_json(case, response):
    return (operation_key(case.operation) in {"POST /api/metrics/resolve", "PUT /api/metric-types/{metric_id}/quality-rules",
                                            "PUT /api/units/{unit_id}", "PUT /api/metrics/{code}", "POST /api/metrics"}
            and response.status_code == 400
            and isinstance(case.body, bytes)
            and response.json() == {"detail": "There was an error parsing the body"})


def _nullable_names(case, response):
    return (operation_key(case.operation) == "PUT /api/metrics/{code}" and response.status_code == 500
            and isinstance(case.body, dict) and "alternative_names" in case.body
            and case.body["alternative_names"] is None
            and response.headers.get("content-type", "").startswith("application/json")
            and response.json() == {"detail": f"Failed to load metric '{case.path_parameters['code']}'. Please contact support."})


KNOWN = (("undeclared-status", missing_catalogue),
         ("server-error", _pagination_overflow), ("undeclared-status", _pagination_overflow),
         ("undeclared-status", _empty_slug), ("undeclared-status", _malformed_json),
         ("server-error", _nullable_names), ("undeclared-status", _nullable_names))


def known_conditions(series_study, missing_ids):
    """Bind precise exclusions to the catalogue state used by this lane."""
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

    def unknown_submetric(case, response):
        if (operation_key(case.operation) not in {"POST /api/metrics", "PUT /api/metrics/{code}"}
                or response.status_code != 422 or not isinstance(case.body, dict)):
            return False
        children = case.body.get("sub_metrics")
        if not isinstance(children, list) or not all(isinstance(child, dict) for child in children):
            return False
        codes = [child.get("code") for child in children]
        if not codes or not all(isinstance(code, str) for code in codes):
            return False
        with Session(series_study.engine) as db:
            active = {row.code for row in db.query(MeasurementType).filter(
                MeasurementType.code.in_(codes), MeasurementType.is_active.is_(True))}
        missing = sorted(set(codes) - active)
        return bool(missing) and response.json() == {
            "detail": f"Unknown or inactive sub-metric codes: {', '.join(missing)}"}

    def nul_catalogue_text(case, response):
        if response.status_code != 500 or response.text != "Internal Server Error" or not isinstance(case.body, dict):
            return False
        key = operation_key(case.operation)
        if key == "POST /api/metrics":
            return any(isinstance(case.body.get(field), str) and "\x00" in case.body[field]
                       for field in ("display_name", "assay_type", "basis"))
        if key == "PUT /api/metrics/{code}":
            children = case.body.get("sub_metrics")
            return isinstance(children, list) and any(
                isinstance(child, dict) and isinstance(child.get("code"), str) and "\x00" in child["code"]
                for child in children)
        return False

    def boolean_numeric_update(case, response):
        return (operation_key(case.operation) == "PUT /api/metrics/{code}" and response.status_code == 200
                and isinstance(case.body, dict)
                and response.headers.get("content-type", "").startswith("application/json")
                and any(type(case.body.get(field)) is bool
                        and response.json().get(field) == float(case.body[field])
                        for field in ("molar_mass", "wavelength")))

    return tuple((cls, known_missing if predicate is missing_catalogue else predicate)
                  for cls, predicate in KNOWN) + (("undeclared-status", missing_unit_reference),
                                                 ("undeclared-status", duplicate_metric),
                                                 ("undeclared-status", null_display_name),
                                                 ("undeclared-status", create_missing_unit),
                                                 ("server-error", numeric_overflow),
                                                 ("undeclared-status", numeric_overflow),
                                                 ("body-schema", unknown_submetric),
                                                 ("server-error", nul_catalogue_text),
                                                 ("undeclared-status", nul_catalogue_text),
                                                 ("accepts-invalid", boolean_numeric_update))


MISSING_ISSUES = {'GET /api/metric-types/selected': 1608, 'GET /api/metric-types/{metric_id}/quality-rules': 1609, 'PUT /api/metric-types/{metric_id}/quality-rules': 1609, 'DELETE /api/metrics/{code}': 1610, 'GET /api/metrics/{code}': 1610, 'PUT /api/metrics/{code}': 1610, 'GET /api/metrics/{code}/history': 1610, 'POST /api/metrics/{code}/review': 1610, 'GET /api/units/{unit_id}': 1611, 'PUT /api/units/{unit_id}': 1611}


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


@pytest.fixture(name="catalogue_admin")
def catalogue_admin_fixture(series_study):
    """Persist the authority used by global catalogue writes."""
    with Session(series_study.engine) as db:
        actor = create_platform_admin(db, f"contract-catalogue-{uuid4().hex}")
        db.commit()
    return actor


OPERATIONS = operations(tag="metrics") + operations(tag="units")
