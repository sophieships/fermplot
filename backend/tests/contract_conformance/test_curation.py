"""Golden-contract coverage for the canonical curation correction API."""

from uuid import uuid4

import pytest
from hypothesis import given
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import DataSource, Measurement, MeasurementType, MetricMapping
from tests.artifact_fixtures import build_study
from tests.contract_conformance._harness import (
    authorized_headers,
    cases,
    check_case,
    operations,
    registered,
    settings,
)
from tests.unit_resolution_support import keyed, mapping_for

pytestmark = pytest.mark.integration
OPERATIONS = operations(tag="curation")


@pytest.fixture
def curation_world(series_study, authed_client, tmp_path):
    """Isolate corrections and remaps from the reference study's runs."""
    client = authed_client(series_study)
    target = build_study(
        client, series_study.engine, series_study.actor, series_study.catalogue, tmp_path
    )
    with Session(target.engine) as db:
        measurement_id = db.scalar(select(Measurement.id).where(Measurement.run_id == target.run_ids[0]))
        source = db.scalar(select(DataSource).where(DataSource.run_id == target.run_ids[0]))
        source_id = source.id
        db.add(MetricMapping(
            id=uuid4(), data_source_id=source_id, column_name="fixture_probe",
            measurement_type_id=target.catalogue["metric_id"],
            unit_id=target.catalogue["unit_id"], resolution_method="manual",
            confidence=100.0, is_confirmed=True,
        ))
        db.commit()
    mapping = mapping_for(str(target.run_ids[0]), "fixture_probe")
    headers = authorized_headers(target.actor)
    action = client.post(
        "/api/curation/measurements/deviation-note",
        headers=keyed(headers),
        json={"measurement_ids": [str(measurement_id)], "note": "Conformance seed"},
    )
    assert action.status_code == 200, action.text
    return target, client, dict(
        measurement_id=measurement_id, data_source_id=source_id,
        mapping_id=mapping.id, action_id=action.json()["id"],
    )


@pytest.mark.conformance_sweep
@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS])
def test_curation(operation, curation_world, ids):
    study, client, resources = curation_world
    identifiers = ids(study, **resources)
    headers = authorized_headers(study.actor)
    with Session(study.engine) as db:
        measurement_ids = {str(value) for value in db.scalars(select(Measurement.id))}
        metric_codes = set(db.scalars(select(MeasurementType.code).where(MeasurementType.is_active)))
    known = (("undeclared-status", lambda case, response: _not_found(
        case, response, identifiers, measurement_ids, metric_codes
    )), *KNOWN)

    def prepare(case, _client):
        case.headers = keyed(case.headers or {})

    @settings
    @given(case=cases(operation, identifiers, headers=headers))
    def valid(case):
        if isinstance(case.body, dict) and "measurement_ids" in case.body:
            case.body["measurement_ids"] = [str(resources["measurement_id"])]
        check_case(case, client, prepare=prepare, known=known)

    @settings
    @given(case=cases(operation, identifiers, missing=True, headers=headers))
    def missing(case):
        check_case(case, client, prepare=prepare, known=known)

    @settings
    @given(case=cases(operation, identifiers, invalid_body=True, headers=headers))
    def invalid(case):
        check_case(case, client, invalid_body=True, prepare=prepare, known=known)

    valid()
    if operation.path_parameters:
        missing()
    if any(body.is_negatable for body in operation.body):
        invalid()


def _operation(path):
    return next(operation for operation in OPERATIONS if operation.path == path)


def _not_found(case, response, identifiers, measurement_ids, metric_codes):
    if (response.status_code != 404
            or response.json() != {"detail": {"code": "not_found"}}):
        return False
    parameters = case.path_parameters or {}
    if any(value == identifiers[name][1] for name, value in parameters.items()):
        return True
    if any(value != identifiers[name][0] for name, value in parameters.items()):
        return False
    if not isinstance(case.body, dict):
        return False
    if "remap" in case.operation.path:
        code = case.body.get("measurement_type_code")
        column = case.body.get("column_name")
        return ((isinstance(code, str) and code not in metric_codes)
                or (isinstance(column, str) and column != "fixture_probe"))
    selected = case.body.get("measurement_ids")
    return (isinstance(selected, list)
            and any(isinstance(value, str) and value not in measurement_ids for value in selected))


def _reversed_conflict(case, response):
    return (case.operation.path == "/api/curation/actions/{action_id}/reverse"
            and response.status_code == 409
            and response.json() == {
                "detail": f"CurationAction {case.path_parameters['action_id']} is not applied"
            })


def _malformed_body(case, response):
    return (case.operation.method == "post"
            and isinstance(case.body, bytes)
            and response.status_code == 400
            and response.json() == {"detail": "There was an error parsing the body"})


def _contains_nul(value):
    if isinstance(value, str):
        return "\0" in value
    if isinstance(value, dict):
        return any(_contains_nul(key) or _contains_nul(item) for key, item in value.items())
    if isinstance(value, list):
        return any(_contains_nul(item) for item in value)
    return False


def _storage_nul(case, response):
    return (case.operation.path in NUL_PATHS
            and response.status_code == 500 and response.text == "Internal Server Error"
            and isinstance(case.body, dict)
            and any(_contains_nul(case.body.get(field)) for field in NUL_PATHS[case.operation.path]))


def _selection_nul(case, response):
    if (response.status_code != 500 or response.text != "Internal Server Error"
            or not isinstance(case.body, dict)):
        return False
    if case.operation.path in SELECTION_PATHS:
        return _contains_nul(case.body.get("selection_query"))
    return (case.operation.path == "/api/curation/measurements/{measurement_id}/edit-value"
            and not _contains_nul(case.body.get("reason"))
            and case.body.get("value_numeric") is None
            and case.body.get("value_text") is None
            and _contains_nul(case.body.get("value_json")))


def _oversized_offset(case, response):
    return (case.operation.path == "/api/runs/{run_id}/curation-actions"
            and response.status_code == 500 and response.text == "Internal Server Error"
            and int((case.query or {}).get("offset", 0)) > 9223372036854775807)


NUL_PATHS = {
    "/api/curation/measurements/mark-invalid": ("reason",),
    "/api/curation/measurements/mark-suspect": ("reason",),
    "/api/curation/measurements/restore-quality": ("reason",),
    "/api/curation/data-sources/{data_source_id}/columns/remap-metric": ("column_name",),
    "/api/curation/measurements/deviation-note": ("note", "reason"),
    "/api/curation/measurements/{measurement_id}/edit-value": ("value_text", "reason"),
    "/api/curation/metric-mappings/{mapping_id}/remap": ("measurement_type_code",),
}
SELECTION_PATHS = [path for path, fields in NUL_PATHS.items() if fields == ("reason",)]
KNOWN = (
    ("undeclared-status", _reversed_conflict),
    ("undeclared-status", _malformed_body),
    *((cls, predicate) for predicate in (_storage_nul, _selection_nul, _oversized_offset)
      for cls in ("server-error", "undeclared-status")),
)


MISSING_ISSUES = {
    "/api/curation/actions/{action_id}/reverse": 1652,
    "/api/curation/data-sources/{data_source_id}/columns/remap-metric": 1653,
    "/api/curation/measurements/deviation-note": 1654,
    "/api/curation/measurements/mark-invalid": 1654,
    "/api/curation/measurements/mark-suspect": 1654,
    "/api/curation/measurements/restore-quality": 1654,
    "/api/curation/measurements/{measurement_id}/edit-value": 1654,
    "/api/curation/metric-mappings/{mapping_id}/remap": 1655,
    "/api/runs/{run_id}/curation-actions": 1656,
    "/api/runs/{run_id}/curation-metrics": 1638,
}


@pytest.mark.parametrize("operation", [registered(op, marks=pytest.mark.xfail(
    strict=True, reason=f"#{MISSING_ISSUES[op.path]}: undeclared curation resource 404"
)) for op in OPERATIONS])
def test_pin_missing_resource(operation, curation_world):
    study, client, resources = curation_world
    path = {parameter.name: str(uuid4()) for parameter in operation.path_parameters}
    body = None
    if operation.method == "post":
        if "reverse" in operation.path:
            body = {"reason": "0"}
        elif "remap" in operation.path:
            body = {"measurement_type_code": "0", "reason": "0"}
            if "columns" in operation.path:
                body["column_name"] = "fixture_probe"
        elif "edit-value" in operation.path:
            body = {"reason": "0", "value_numeric": 1}
        else:
            body = {"measurement_ids": [str(uuid4())], "reason": "0", "note": "0"}
    arguments = dict(path_parameters=path, headers=keyed(authorized_headers(study.actor)))
    if body is not None:
        arguments.update(body=body, media_type="application/json")
    check_case(operation.Case(**arguments), client)


@pytest.fixture
def reversed_action(curation_world):
    """Apply one reversal before checking the repeated reversal refusal."""
    study, client, resources = curation_world
    operation = _operation("/api/curation/actions/{action_id}/reverse")
    arguments = dict(path_parameters={"action_id": str(resources["action_id"])},
                     body={"reason": "0"}, media_type="application/json")
    response = client.post(
        operation.Case(**arguments).formatted_path, json={"reason": "0"},
        headers=keyed(authorized_headers(study.actor)),
    )
    assert response.status_code == 200, response.text
    return study, client, operation, arguments


@pytest.mark.xfail(strict=True, reason="#1657: repeated reversal returns undeclared 409")
def test_pin_reversed_action(reversed_action):
    study, client, operation, arguments = reversed_action
    check_case(operation.Case(**arguments, headers=keyed(authorized_headers(study.actor))), client)


@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS if op.method == "post"])
@pytest.mark.xfail(strict=True, reason="#1561: malformed request bytes return undeclared 400")
def test_pin_malformed_body(operation, curation_world):
    study, client, resources = curation_world
    parameters = {parameter.name: str(resources[parameter.name]) for parameter in operation.path_parameters}
    check_case(operation.Case(path_parameters=parameters, body=b"\xce", media_type="application/json",
                              headers=keyed(authorized_headers(study.actor))), client, invalid_body=True)


@pytest.mark.parametrize("path", [pytest.param(path, marks=() if "edit-value" in path else pytest.mark.xfail(
    strict=True, reason=("contract-conformance server-error: NUL in metric query; #1686"
                         if "metric-mappings" in path
                         else "#1659: NUL in column query returns 500" if "data-sources" in path
                         else "#1658: NUL fails curation action insertion")
)) for path in NUL_PATHS])
def test_pin_storage_nul(path, curation_world):
    study, client, resources = curation_world
    operation = _operation(path)
    parameters = {parameter.name: str(resources[parameter.name]) for parameter in operation.path_parameters}
    if "data-sources" in path:
        body = {"column_name": "\0", "measurement_type_code": "0", "reason": "0"}
    elif "metric-mappings" in path:
        body = {"measurement_type_code": "\0", "reason": "0"}
    elif "edit-value" in path:
        body = {"reason": "0", "value_text": "\0"}
    elif "deviation-note" in path:
        body = {"measurement_ids": [str(resources["measurement_id"])], "note": "\0"}
    else:
        body = {"measurement_ids": [str(resources["measurement_id"])], "reason": "\0"}
    check_case(operation.Case(path_parameters=parameters, body=body, media_type="application/json",
                              headers=keyed(authorized_headers(study.actor))), client)


def test_pin_edit_reason_nul(curation_world):
    study, client, resources = curation_world
    operation = _operation("/api/curation/measurements/{measurement_id}/edit-value")
    check_case(operation.Case(path_parameters={"measurement_id": str(resources["measurement_id"])},
                              body={"reason": "\0", "value_json": []}, media_type="application/json",
                              headers=keyed(authorized_headers(study.actor))), client)


@pytest.mark.parametrize("field,value", [("value_json", []), ("value_text", "0")], ids=["json", "text"])
def test_pin_nonnumeric_edit(field, value, curation_world):
    study, client, resources = curation_world
    operation = _operation("/api/curation/measurements/{measurement_id}/edit-value")
    response = check_case(operation.Case(
        path_parameters={"measurement_id": str(resources["measurement_id"])},
        body={"reason": "0", field: value}, media_type="application/json",
        headers=keyed(authorized_headers(study.actor)),
    ), client)
    assert response.status_code == 422
    assert response.json() == {"detail": {"code": "value_kind_change"}}


def test_numeric_edit_preserves_value_kind(curation_world):
    study, client, resources = curation_world
    operation = _operation("/api/curation/measurements/{measurement_id}/edit-value")
    response = check_case(operation.Case(
        path_parameters={"measurement_id": str(resources["measurement_id"])},
        body={"reason": "Transcription error", "value_numeric": 7.25},
        media_type="application/json", headers=keyed(authorized_headers(study.actor)),
    ), client)
    assert response.status_code == 200
    assert response.json()["action_type"] == "edit_value"
    with Session(study.engine) as db:
        measurement = db.get(Measurement, resources["measurement_id"])
        assert measurement.value_numeric == 7.25
        assert measurement.value_condition == "finite"


@pytest.mark.xfail(strict=True, reason="#1661: curation action offset exceeds bigint")
def test_pin_oversized_offset(curation_world):
    study, client, _ = curation_world
    operation = _operation("/api/runs/{run_id}/curation-actions")
    check_case(operation.Case(path_parameters={"run_id": str(study.run_ids[0])},
                              query={"offset": 9223372036854775808},
                              headers=authorized_headers(study.actor)), client)


@pytest.mark.parametrize("path", SELECTION_PATHS)
@pytest.mark.xfail(strict=True, reason="#1658: NUL in selection JSON fails curation action insertion")
def test_pin_selection_nul(path, curation_world):
    study, client, resources = curation_world
    operation = _operation(path)
    check_case(operation.Case(body={"measurement_ids": [str(resources["measurement_id"])],
                                   "reason": "0", "selection_query": {"\0": None}},
                              media_type="application/json",
                              headers=keyed(authorized_headers(study.actor))), client)


@pytest.mark.parametrize("path", [pytest.param(path, marks=pytest.mark.xfail(
    strict=True, reason=f"#{MISSING_ISSUES[path]}: missing remap target returns undeclared 404"
)) for path in (
    "/api/curation/metric-mappings/{mapping_id}/remap",
    "/api/curation/data-sources/{data_source_id}/columns/remap-metric",
)])
def test_pin_missing_remap_target(path, curation_world):
    study, client, resources = curation_world
    operation = _operation(path)
    parameters = {parameter.name: str(resources[parameter.name]) for parameter in operation.path_parameters}
    body = {"measurement_type_code": "0", "reason": "0"}
    if "columns" in path:
        body["column_name"] = "0"
    check_case(operation.Case(path_parameters=parameters, body=body, media_type="application/json",
                              headers=keyed(authorized_headers(study.actor))), client)


def test_pin_edit_json_nul(curation_world):
    study, client, resources = curation_world
    operation = _operation("/api/curation/measurements/{measurement_id}/edit-value")
    check_case(operation.Case(path_parameters={"measurement_id": str(resources["measurement_id"])},
                              body={"reason": "0", "value_json": {"\0": None}},
                              media_type="application/json",
                              headers=keyed(authorized_headers(study.actor))), client)


@pytest.mark.xfail(strict=True, reason="contract-conformance server-error: NUL in deviation reason; #1658")
def test_pin_deviation_reason_nul(curation_world):
    study, client, resources = curation_world
    check_case(_operation("/api/curation/measurements/deviation-note").Case(
        body={"measurement_ids": [str(resources["measurement_id"])], "note": "0", "reason": "\0"},
        media_type="application/json", headers=keyed(authorized_headers(study.actor)),
    ), client)
