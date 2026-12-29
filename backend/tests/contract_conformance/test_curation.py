"""Golden-contract coverage for the canonical curation correction API."""

from uuid import uuid4

import pytest
from hypothesis import given
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import (
    DataSource,
    MeasurementChannel,
    MeasurementPointOverride,
    MeasurementType,
    MetricMapping,
    Unit,
)
from tests.artifact_fixtures import build_study
from tests.contract_conformance._harness import (
    assert_nul_refused,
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
        source = db.scalar(select(DataSource).where(DataSource.run_id == target.run_ids[0]))
        source_id = source.id
        channel = db.scalars(
            select(MeasurementChannel).where(MeasurementChannel.data_source_id == source_id)
        ).first()
        point = {
            "data_source_id": str(source_id),
            "column_name": channel.column_name,
            "row_index": channel.row_index[0],
        }
        seen = {
            "measurement_type_id": str(channel.measurement_type_id),
            "unit": db.scalar(select(Unit.symbol).where(Unit.id == channel.unit_id))
            or channel.unit_symbol,
        }
        db.add(
            MetricMapping(
                id=uuid4(),
                data_source_id=source_id,
                column_name="fixture_probe",
                measurement_type_id=target.catalogue["metric_id"],
                unit_id=target.catalogue["unit_id"],
                unit_origin="mapping",
                unit_resolution="resolved",
                resolution_method="manual",
                confidence=100.0,
                is_confirmed=True,
            )
        )
        db.commit()
    mapping = mapping_for(str(target.run_ids[0]), "fixture_probe")
    headers = authorized_headers(target.actor)
    action = client.post(
        "/api/curation/measurements/deviation-note",
        headers=keyed(headers),
        json={"points": [point], "note": "Conformance seed", "change_reason": "data_curation"},
    )
    assert action.status_code == 200, action.text
    return (
        target,
        client,
        dict(
            point=point,
            seen=seen,
            data_source_id=source_id,
            mapping_id=mapping.id,
            action_id=action.json()["id"],
        ),
    )


@pytest.mark.conformance_sweep
@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS])
def test_curation(operation, curation_world, ids):
    study, client, resources = curation_world
    identifiers = ids(study, **resources)
    headers = authorized_headers(study.actor)
    with Session(study.engine) as db:
        metric_codes = set(
            db.scalars(select(MeasurementType.code).where(MeasurementType.is_active))
        )

    def not_found(case, response):
        return _not_found(case, response, identifiers, resources["point"], metric_codes)

    def prepare(case, _client):
        case.headers = keyed(case.headers or {})

    @settings
    @given(case=cases(operation, identifiers, headers=headers))
    def valid(case):
        if isinstance(case.body, dict) and "points" in case.body:
            case.body["points"] = [resources["point"]]
        if isinstance(case.body, dict) and "point" in case.body:
            case.body["point"] = resources["point"]
            case.body.update(resources["seen"])
        check_case(case, client, prepare=prepare, not_found=not_found)

    @settings
    @given(case=cases(operation, identifiers, missing=True, headers=headers))
    def missing(case):
        check_case(case, client, prepare=prepare, not_found=not_found)

    @settings
    @given(case=cases(operation, identifiers, invalid_body=True, headers=headers))
    def invalid(case):
        check_case(case, client, invalid_body=True, prepare=prepare, not_found=not_found)

    valid()
    if operation.path_parameters:
        missing()
    if any(body.is_negatable for body in operation.body):
        invalid()


def _operation(path):
    return next(operation for operation in OPERATIONS if operation.path == path)


def _not_found(case, response, identifiers, point, metric_codes):
    if response.status_code != 404 or response.json() != {"detail": {"code": "not_found"}}:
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
        return (isinstance(code, str) and code not in metric_codes) or (
            isinstance(column, str) and column != "fixture_probe"
        )
    selected = case.body.get("points", [case.body.get("point")])
    return isinstance(selected, list) and any(value != point for value in selected)


NUL_PATHS = {
    "/api/curation/measurements/mark-invalid": "reason",
    "/api/curation/measurements/mark-suspect": "reason",
    "/api/curation/measurements/restore-quality": "reason",
    "/api/curation/data-sources/{data_source_id}/columns/remap-metric": "column_name",
    "/api/curation/measurements/deviation-note": "note",
    "/api/curation/measurements/edit-value": "reason",
    "/api/curation/metric-mappings/{mapping_id}/remap": "measurement_type_code",
}
SELECTION_PATHS = [
    path
    for path, field in NUL_PATHS.items()
    if field == "reason" and path != "/api/curation/measurements/edit-value"
]


@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS])
def test_pin_missing_resource(operation, curation_world):
    study, client, resources = curation_world
    path = {parameter.name: str(uuid4()) for parameter in operation.path_parameters}
    body = None
    if operation.method == "post":
        if "reverse" in operation.path:
            body = {"reason": "0", "change_reason": "data_curation"}
        elif "remap" in operation.path:
            body = {"measurement_type_code": "0", "reason": "0", "change_reason": "data_curation"}
            if "columns" in operation.path:
                body["column_name"] = "fixture_probe"
        elif "edit-value" in operation.path:
            body = {
                "point": _missing_point(),
                "measurement_type_id": str(uuid4()),
                "unit": None,
                "reason": "0",
                "value_numeric": 1,
                "change_reason": "data_curation",
            }
        else:
            body = {
                "points": [_missing_point()],
                "reason": "0",
                "note": "0",
                "change_reason": "data_curation",
            }
    arguments = dict(path_parameters=path, headers=keyed(authorized_headers(study.actor)))
    if body is not None:
        arguments.update(body=body, media_type="application/json")
    response = check_case(operation.Case(**arguments), client)
    assert (response.status_code, response.json()) == (404, {"detail": {"code": "not_found"}})


def _missing_point() -> dict:
    return {"data_source_id": str(uuid4()), "column_name": "0", "row_index": 0}


@pytest.fixture
def reversed_action(curation_world):
    """Apply one reversal before checking the repeated reversal refusal."""
    study, client, resources = curation_world
    operation = _operation("/api/curation/actions/{action_id}/reverse")
    arguments = dict(
        path_parameters={"action_id": str(resources["action_id"])},
        body={"reason": "0", "change_reason": "data_curation"},
        media_type="application/json",
    )
    response = client.post(
        operation.Case(**arguments).formatted_path,
        json={"reason": "0", "change_reason": "data_curation"},
        headers=keyed(authorized_headers(study.actor)),
    )
    assert response.status_code == 200, response.text
    return study, client, operation, arguments


def test_pin_reversed_action(reversed_action):
    study, client, operation, arguments = reversed_action
    response = check_case(
        operation.Case(**arguments, headers=keyed(authorized_headers(study.actor))), client
    )
    action_id = arguments["path_parameters"]["action_id"]
    assert (response.status_code, response.json()) == (
        409,
        {
            "detail": {
                "code": "curation_action_not_applied",
                "message": f"CurationAction {action_id} is not applied",
            }
        },
    )


@pytest.mark.parametrize("path", NUL_PATHS)
def test_pin_storage_nul(path, curation_world):
    study, client, resources = curation_world
    operation = _operation(path)
    parameters = {
        parameter.name: str(resources[parameter.name]) for parameter in operation.path_parameters
    }
    if "data-sources" in path:
        body = {"measurement_type_code": "0", "reason": "0"}
    elif "metric-mappings" in path:
        body = {"reason": "0"}
    elif "edit-value" in path:
        body = {"point": resources["point"], **resources["seen"], "value_numeric": 1}
    else:
        body = {"points": [resources["point"]]}
    body = {**body, NUL_PATHS[path]: "\0", "change_reason": "data_curation"}
    response = check_case(
        operation.Case(
            path_parameters=parameters,
            body=body,
            media_type="application/json",
            headers=keyed(authorized_headers(study.actor)),
        ),
        client,
    )
    assert_nul_refused(response, "body", NUL_PATHS[path])


def test_pin_point_column_nul(curation_world):
    study, client, resources = curation_world
    operation = _operation("/api/curation/measurements/edit-value")
    response = check_case(
        operation.Case(
            body={
                "point": {**resources["point"], "column_name": "\0"},
                **resources["seen"],
                "reason": "0",
                "value_numeric": 1,
                "change_reason": "data_curation",
            },
            media_type="application/json",
            headers=keyed(authorized_headers(study.actor)),
        ),
        client,
    )
    assert_nul_refused(response, "body", "point", "column_name")


def test_numeric_edit_overrides_the_value(curation_world):
    study, client, resources = curation_world
    operation = _operation("/api/curation/measurements/edit-value")
    response = check_case(
        operation.Case(
            body={
                "point": resources["point"],
                **resources["seen"],
                "reason": "Transcription error",
                "value_numeric": 7.25,
                "change_reason": "correction",
            },
            media_type="application/json",
            headers=keyed(authorized_headers(study.actor)),
        ),
        client,
    )
    assert response.status_code == 200
    assert response.json()["action_type"] == "edit_value"
    with Session(study.engine) as db:
        override = db.scalars(select(MeasurementPointOverride)).one()
        assert (override.quality, override.value) == (None, 7.25)


def test_pin_edit_of_a_point_on_another_metric(curation_world):
    study, client, resources = curation_world
    operation = _operation("/api/curation/measurements/edit-value")
    response = check_case(
        operation.Case(
            body={
                "point": resources["point"],
                **resources["seen"],
                "measurement_type_id": str(uuid4()),
                "reason": "Stale",
                "value_numeric": 7.25,
                "change_reason": "correction",
            },
            media_type="application/json",
            headers=keyed(authorized_headers(study.actor)),
        ),
        client,
    )
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert {key: detail[key] for key in ("code", *resources["seen"])} == {
        "code": "point_channel_changed",
        **resources["seen"],
    }
    with Session(study.engine) as db:
        assert (
            db.scalars(
                select(MeasurementPointOverride).where(
                    MeasurementPointOverride.data_source_id == resources["data_source_id"]
                )
            ).all()
            == []
        )


def test_pin_oversized_offset(curation_world):
    study, client, _ = curation_world
    operation = _operation("/api/runs/{run_id}/curation-actions")
    response = check_case(
        operation.Case(
            path_parameters={"run_id": str(study.run_ids[0])},
            query={"offset": 9223372036854775808},
            headers=authorized_headers(study.actor),
        ),
        client,
    )
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", "offset"]


@pytest.mark.parametrize("path", SELECTION_PATHS)
def test_pin_selection_nul(path, curation_world):
    study, client, resources = curation_world
    operation = _operation(path)
    response = check_case(
        operation.Case(
            body={
                "points": [resources["point"]],
                "reason": "0",
                "selection_query": {"\0": None},
                "change_reason": "data_curation",
            },
            media_type="application/json",
            headers=keyed(authorized_headers(study.actor)),
        ),
        client,
    )
    assert_nul_refused(response, "body", "selection_query", "\0")


@pytest.mark.parametrize(
    "path",
    [
        "/api/curation/metric-mappings/{mapping_id}/remap",
        "/api/curation/data-sources/{data_source_id}/columns/remap-metric",
    ],
)
def test_pin_missing_remap_target(path, curation_world):
    study, client, resources = curation_world
    operation = _operation(path)
    parameters = {
        parameter.name: str(resources[parameter.name]) for parameter in operation.path_parameters
    }
    body = {"measurement_type_code": "0", "reason": "0", "change_reason": "data_curation"}
    if "columns" in path:
        body["column_name"] = "0"
    response = check_case(
        operation.Case(
            path_parameters=parameters,
            body=body,
            media_type="application/json",
            headers=keyed(authorized_headers(study.actor)),
        ),
        client,
    )
    assert (response.status_code, response.json()) == (404, {"detail": {"code": "not_found"}})


def test_pin_deviation_reason_nul(curation_world):
    study, client, resources = curation_world
    response = check_case(
        _operation("/api/curation/measurements/deviation-note").Case(
            body={
                "points": [resources["point"]],
                "note": "0",
                "reason": "\0",
                "change_reason": "data_curation",
            },
            media_type="application/json",
            headers=keyed(authorized_headers(study.actor)),
        ),
        client,
    )
    assert_nul_refused(response, "body", "reason")
