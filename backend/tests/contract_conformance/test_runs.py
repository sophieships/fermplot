"""Golden-contract requests for run discovery, reads and scoped commands."""

import base64

from uuid import uuid4

import pytest
from hypothesis import given
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID, WORKSPACE_ADMIN_USER_ID
from app.models.core import Acquisition
from app.models.domain import Run
from tests.contract_conformance._harness import (
    authorized_headers,
    cases,
    check_case,
    operations,
    registered,
    schema,
    operation_key,
    settings,
)

pytestmark = pytest.mark.integration
OPERATIONS = operations(tag="runs")


@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS])
def test_runs(operation, series_study, authed_client, ids, principal_factory):
    actor = principal_factory(
        "admin", id=WORKSPACE_ADMIN_USER_ID, principal_type="user",
        workspace_id=DEVELOPMENT_SANDBOX_ID,
    )
    client = authed_client(series_study, actor)
    headers = authorized_headers(actor)
    identifiers = ids(series_study)
    if any(parameter.name == "phase_id" for parameter in operation.path_parameters):
        phase = client.post(
            f"/api/runs/{series_study.run_ids[0]}/phases",
            headers={**headers, "Idempotency-Key": str(uuid4())},
            json={"phase_type": "production", "start_time_hours": 0},
        )
        assert phase.status_code == 201, phase.text
        identifiers.update(ids(series_study, phase_id=phase.json()["result"]["id"]))

    acquisition_ids = set()
    if operation.path == "/api/runs/{run_id}/acquisitions":
        with Session(series_study.engine) as db:
            acquisition_ids = {str(row.id) for row in db.query(Acquisition).filter(
                Acquisition.run_id == series_study.run_ids[0],
            )}
    known = _known(identifiers, acquisition_ids)

    def prepare(case, client):
        case.headers = {**(case.headers or {}), "Idempotency-Key": str(uuid4())}
        if case.method == "DELETE":
            with Session(series_study.engine) as db:
                target = Run(
                    id=uuid4(), workspace_id=DEVELOPMENT_SANDBOX_ID,
                    name="Disposable conformance run", status="completed", timezone="UTC",
                )
                db.add(target)
                db.commit()
                case.path_parameters["run_id"] = str(target.id)

    @settings
    @given(case=cases(operation, identifiers, headers=headers))
    def valid(case):
        check_case(case, client, prepare=prepare, known=known)

    @settings
    @given(case=cases(operation, identifiers, missing=True, headers=headers))
    def missing(case):
        case.headers = {**(case.headers or {}), "Idempotency-Key": str(uuid4())}
        check_case(case, client, known=known)

    @settings
    @given(case=cases(operation, identifiers, invalid_body=True, headers=headers))
    def invalid(case):
        check_case(case, client, invalid_body=True, prepare=prepare, known=known)

    valid()
    if operation.path_parameters:
        missing()
    if any(body.is_negatable for body in operation.body):
        invalid()


PINS = [
    {'id': 'runs-01', 'method': 'GET', 'path': '/api/runs/{run_id}', 'query': [], 'body': None, 'status': 404, 'response': {'detail': {'code': 'not_found'}}, 'missing': True, 'issue': 1666, 'failure_class': 'undeclared-status'},
    {'id': 'runs-02', 'method': 'GET', 'path': '/api/runs', 'query': [['started_after', '']], 'body': None, 'status': 422, 'response': {'detail': 'started_after must be an ISO 8601 date or datetime'}, 'missing': False, 'issue': 1667, 'failure_class': 'body-schema'},
    {'id': 'runs-03', 'method': 'GET', 'path': '/api/runs', 'query': [['started_before', '']], 'body': None, 'status': 422, 'response': {'detail': 'started_before must be an ISO 8601 date or datetime'}, 'missing': False, 'issue': 1667, 'failure_class': 'body-schema'},
    {'id': 'runs-04', 'method': 'GET', 'path': '/api/runs', 'query': [['tag', '']], 'body': None, 'status': 422, 'response': {'detail': 'tag values cannot be empty'}, 'missing': False, 'issue': 1667, 'failure_class': 'body-schema'},
    {'id': 'runs-05', 'method': 'GET', 'path': '/api/runs', 'query': [['experiment_id', '1c6a5c96-4a55-117b-801f-0b0cdb08475b'], ['unassigned', 'true']], 'body': None, 'status': 422, 'response': {'detail': 'unassigned cannot be combined with experiment_id'}, 'missing': False, 'issue': 1667, 'failure_class': 'body-schema'},
    {'id': 'runs-06', 'method': 'GET', 'path': '/api/runs/facets', 'query': [['started_after', '']], 'body': None, 'status': 422, 'response': {'detail': 'started_after must be an ISO 8601 date or datetime'}, 'missing': False, 'issue': 1667, 'failure_class': 'body-schema'},
    {'id': 'runs-07', 'method': 'GET', 'path': '/api/runs/facets', 'query': [['started_before', '']], 'body': None, 'status': 422, 'response': {'detail': 'started_before must be an ISO 8601 date or datetime'}, 'missing': False, 'issue': 1667, 'failure_class': 'body-schema'},
    {'id': 'runs-08', 'method': 'GET', 'path': '/api/runs/facets', 'query': [['status', '']], 'body': None, 'status': 422, 'response': {'detail': 'status values cannot be empty'}, 'missing': False, 'issue': 1667, 'failure_class': 'body-schema'},
    {'id': 'runs-09', 'method': 'GET', 'path': '/api/runs/summary', 'query': [['ids', 'e3e70682-c209-1cac-a29f-6fbed82c07cd'], ['columns', '']], 'body': None, 'status': 422, 'response': {'detail': 'columns entries must look like metric:<code>:<aggregation>'}, 'missing': False, 'issue': 1668, 'failure_class': 'body-schema'},
    {'id': 'runs-10', 'method': 'POST', 'path': '/api/runs/compare', 'query': [], 'body': {'encoding': 'base64', 'data': 'gA=='}, 'status': 400, 'response': {'detail': 'There was an error parsing the body'}, 'missing': False, 'issue': 1561, 'failure_class': 'undeclared-status'},
    {'id': 'runs-11', 'method': 'DELETE', 'path': '/api/runs/{run_id}', 'query': [['reason', '\x00']], 'body': None, 'status': 500, 'response': 'Internal Server Error', 'missing': False, 'issue': 1669, 'failure_class': 'server-error'},
    {'id': 'runs-12', 'method': 'PATCH', 'path': '/api/runs/{run_id}', 'query': [], 'body': {'description': None}, 'status': 404, 'response': {'detail': {'code': 'not_found'}}, 'missing': True, 'issue': 1632, 'failure_class': 'undeclared-status'},
    {'id': 'runs-13', 'method': 'GET', 'path': '/api/runs/{run_id}/acquisitions', 'query': [['ids', 'e3e70682-c209-1cac-a29f-6fbed82c07cd'], ['offset', 2]], 'body': None, 'status': 422, 'response': {'detail': {'code': 'invalid_response_input_selection'}}, 'missing': False, 'issue': 1670, 'failure_class': 'body-schema'},
    {'id': 'runs-14', 'method': 'GET', 'path': '/api/runs/{run_id}/acquisitions', 'query': [], 'body': None, 'status': 404, 'response': {'detail': {'code': 'not_found'}}, 'missing': True, 'issue': 1608, 'failure_class': 'undeclared-status'},
    {'id': 'runs-15', 'method': 'GET', 'path': '/api/runs/{run_id}/data', 'query': [['series_representation', 'acquisition-v1'], ['catalog', '0000000000000000000000000000000000000000000000000000000000000000']], 'body': None, 'status': 409, 'response': {'detail': {'code': 'run_data_revision_mismatch', 'current_data_revision': '0', 'current_catalog_fingerprint': '094fd6b56a8e0a5be7796cc956b4e375392211f425692ff7cfbd7fc26671ac9f'}}, 'missing': False, 'issue': 1671, 'failure_class': 'undeclared-status'},
    {'id': 'runs-16', 'method': 'GET', 'path': '/api/runs/{run_id}/data', 'query': [['series_representation', 'acquisition-v1'], ['rev', 'x']], 'body': None, 'status': 422, 'response': {'detail': 'rev must be a canonical nonnegative decimal revision'}, 'missing': False, 'issue': 1672, 'failure_class': 'body-schema'},
    {'id': 'runs-17', 'method': 'GET', 'path': '/api/runs/{run_id}/data', 'query': [['series_representation', 'acquisition-v1'], ['quality', 'z']], 'body': None, 'status': 422, 'response': {'detail': "quality must be one of: good, suspect, bad (got 'z')"}, 'missing': False, 'issue': 1672, 'failure_class': 'body-schema'},
    {'id': 'runs-18', 'method': 'GET', 'path': '/api/runs/{run_id}/data', 'query': [['series_representation', 'acquisition-v1'], ['quality', '']], 'body': None, 'status': 422, 'response': {'detail': 'quality filter must include at least one of good, suspect, bad'}, 'missing': False, 'issue': 1672, 'failure_class': 'body-schema'},
    {'id': 'runs-19', 'method': 'GET', 'path': '/api/runs/{run_id}/data', 'query': [['series_representation', 'acquisition-v1'], ['start_hours', 1], ['end_hours', 0]], 'body': None, 'status': 422, 'response': {'detail': 'start_hours must be less than or equal to end_hours'}, 'missing': False, 'issue': 1672, 'failure_class': 'body-schema'},
    {'id': 'runs-20', 'method': 'GET', 'path': '/api/runs/{run_id}/events', 'query': [], 'body': None, 'status': 404, 'response': {'detail': {'code': 'not_found'}}, 'missing': True, 'issue': 1666, 'failure_class': 'undeclared-status'},
    {'id': 'runs-21', 'method': 'POST', 'path': '/api/runs/{run_id}/events', 'query': [], 'body': {'event_type': ''}, 'status': 404, 'response': {'detail': {'code': 'not_found'}}, 'missing': True, 'issue': 1632, 'failure_class': 'undeclared-status'},
    {'id': 'runs-22', 'method': 'GET', 'path': '/api/runs/{run_id}/export', 'query': [['include', '']], 'body': None, 'status': 422, 'response': {'detail': "unknown export components: ''; choose from metadata, timeseries, assays, events, phases, sources, audit"}, 'missing': False, 'issue': 1673, 'failure_class': 'body-schema'},
    {'id': 'runs-23', 'method': 'GET', 'path': '/api/runs/{run_id}/phases', 'query': [], 'body': None, 'status': 404, 'response': {'detail': {'code': 'not_found'}}, 'missing': True, 'issue': 1666, 'failure_class': 'undeclared-status'},
    {'id': 'runs-24', 'method': 'POST', 'path': '/api/runs/{run_id}/phases', 'query': [], 'body': {'phase_type': '0', 'start_event_id': 'e3e70682-c209-1cac-a29f-6fbed82c07cd'}, 'status': 422, 'response': {'detail': 'start_event_id not found'}, 'missing': False, 'issue': 1674, 'failure_class': 'body-schema'},
    {'id': 'runs-25', 'method': 'PUT', 'path': '/api/runs/{run_id}/phases/{phase_id}', 'query': [], 'body': {'start_time_hours': None}, 'status': 422, 'response': {'detail': 'process phase requires start_event_id, start_ts_utc, or start_time_hours'}, 'missing': False, 'issue': 1674, 'failure_class': 'body-schema'},
    {'id': 'runs-26', 'method': 'GET', 'path': '/api/runs', 'query': [['status', '']], 'body': None, 'status': 422, 'response': {'detail': 'status values cannot be empty'}, 'missing': False, 'issue': 1667, 'failure_class': 'body-schema'},
    {'id': 'runs-27', 'method': 'GET', 'path': '/api/runs/facets', 'query': [['experiment_id', 'e3e70682-c209-1cac-a29f-6fbed82c07cd'], ['unassigned', 'true']], 'body': None, 'status': 422, 'response': {'detail': 'unassigned cannot be combined with experiment_id'}, 'missing': False, 'issue': 1667, 'failure_class': 'body-schema'},
    {'id': 'runs-28', 'method': 'DELETE', 'path': '/api/runs/{run_id}', 'query': [], 'body': None, 'status': 404, 'response': {'detail': {'code': 'not_found'}}, 'missing': True, 'issue': 1632, 'failure_class': 'undeclared-status'},
    {'id': 'runs-29', 'method': 'PATCH', 'path': '/api/runs/{run_id}', 'query': [], 'body': {'description': '\x00'}, 'status': 500, 'response': 'Internal Server Error', 'missing': False, 'issue': 1675, 'failure_class': 'server-error'},
    {'id': 'runs-30', 'method': 'GET', 'path': '/api/runs/{run_id}/acquisitions', 'query': [['ids', 'e3e70682-c209-1cac-a29f-6fbed82c07cd']], 'body': None, 'status': 404, 'response': {'detail': {'code': 'not_found'}}, 'missing': False, 'missing_acquisition': True, 'issue': 1608, 'failure_class': 'undeclared-status'},
    {'id': 'runs-31', 'method': 'GET', 'path': '/api/runs/{run_id}/data', 'query': [['series_representation', 'acquisition-v1'], ['metrics', '']], 'body': None, 'status': 422, 'response': {'detail': 'metrics entries must not be blank'}, 'missing': False, 'issue': 1672, 'failure_class': 'body-schema'},
    {'id': 'runs-32', 'method': 'POST', 'path': '/api/runs/{run_id}/events', 'query': [], 'body': {'event_type': '\x00'}, 'status': 500, 'response': 'Internal Server Error', 'missing': False, 'issue': 1676, 'failure_class': 'server-error'},
    {'id': 'runs-33', 'method': 'GET', 'path': '/api/runs/{run_id}/export', 'query': [], 'body': None, 'status': 404, 'response': {'detail': {'code': 'not_found'}}, 'missing': True, 'issue': 1666, 'failure_class': 'undeclared-status'},
    {'id': 'runs-34', 'method': 'POST', 'path': '/api/runs/{run_id}/phases', 'query': [], 'body': {'phase_type': 'production', 'start_time_hours': 0, 'end_event_id': 'e3e70682-c209-1cac-a29f-6fbed82c07cd'}, 'status': 422, 'response': {'detail': 'end_event_id not found'}, 'missing': False, 'issue': 1674, 'failure_class': 'body-schema'},
    {'id': 'runs-35', 'method': 'PUT', 'path': '/api/runs/{run_id}/phases/{phase_id}', 'query': [], 'body': {'end_event_id': 'e3e70682-c209-1cac-a29f-6fbed82c07cd'}, 'status': 422, 'response': {'detail': 'end_event_id not found'}, 'missing': False, 'issue': 1674, 'failure_class': 'body-schema'},
    {'id': 'runs-36', 'method': 'GET', 'path': '/api/runs/facets', 'query': [['tag', '']], 'body': None, 'status': 422, 'response': {'detail': 'tag values cannot be empty'}, 'missing': False, 'issue': 1667, 'failure_class': 'body-schema'},
    {'id': 'runs-37', 'method': 'PUT', 'path': '/api/runs/{run_id}/phases/{phase_id}', 'query': [], 'body': {'description': '', 'end_event_id': '24ca4c91-5fa8-38a7-8e7f-ef06ed5e2838', 'end_time_hours': None, 'end_ts_utc': '9356-03-21T06:53:52Z', 'phase_type': None, 'start_event_id': 'd1fba9f9-23de-1f50-81f1-8df9964acd36', 'start_time_hours': None, 'start_ts_utc': '2000-01-01T03:21:06Z'}, 'status': 422, 'response': {'detail': 'start_event_id not found'}, 'missing': False, 'issue': 1674, 'failure_class': 'body-schema'},
]


def _matches_pin(pin, case, response, missing_run_id, existing_run_id, acquisition_ids):
    if operation_key(case.operation) != pin["method"] + " " + pin["path"]:
        return False
    if response.status_code != pin["status"]:
        return False
    if pin["missing"] and (case.path_parameters or {}).get("run_id") != missing_run_id:
        return False
    if pin.get("missing_acquisition"):
        if (case.path_parameters or {}).get("run_id") != existing_run_id:
            return False
        selected = (case.query or {}).get("ids", [])
        selected = selected if isinstance(selected, list) else [selected]
        if not selected or not any(str(value) not in acquisition_ids for value in selected):
            return False
    if pin["status"] == 500:
        if pin["method"] == "DELETE":
            has_nul = "\x00" in (case.query or {}).get("reason", "")
        else:
            field = "description" if pin["method"] == "PATCH" else "event_type"
            has_nul = isinstance(case.body, dict) and isinstance(case.body.get(field), str) and "\x00" in case.body[field]
        return has_nul and response.text == pin["response"]
    body = response.json()
    expected = pin["response"]
    if pin["status"] == 409:
        return body.get("detail", {}).get("code") == expected["detail"]["code"]
    if pin["status"] == 400:
        return isinstance(case.body, bytes) and body == expected
    if pin["status"] == 422 and isinstance(expected.get("detail"), str):
        if expected["detail"].startswith("quality must be one of:"):
            return isinstance(body.get("detail"), str) and body["detail"].startswith("quality must be one of: good, suspect, bad (got ")
        if expected["detail"].startswith("unknown export components:"):
            return isinstance(body.get("detail"), str) and body["detail"].startswith("unknown export components: ") and body["detail"].endswith("; choose from metadata, timeseries, assays, events, phases, sources, audit")
    return body == expected


def _known(identifiers, acquisition_ids):
    return tuple(
        (cls, lambda case, response, pin=pin: _matches_pin(
            pin, case, response, identifiers["run_id"][1], identifiers["run_id"][0], acquisition_ids,
        ))
        for pin in PINS
        for cls in (("server-error", "undeclared-status") if pin["status"] == 500 else
                    ("body-schema",) if pin["status"] == 422 else ("undeclared-status",))
    )


@pytest.mark.parametrize("pin", [
    pytest.param(pin, id=pin["id"], marks=pytest.mark.xfail(
        strict=True, reason=f"#{pin['issue']} contract-conformance {pin['failure_class']}: {pin['method']} {pin['path']}",
    )) for pin in PINS
])
def test_pin_runs(pin, series_study, authed_client, principal_factory):
    actor = principal_factory(
        "admin", id=WORKSPACE_ADMIN_USER_ID, principal_type="user",
        workspace_id=DEVELOPMENT_SANDBOX_ID,
    )
    client = authed_client(series_study, actor)
    headers = {**authorized_headers(actor), "Idempotency-Key": str(uuid4())}
    parameters = {}
    if "{run_id}" in pin["path"]:
        parameters["run_id"] = str(uuid4() if pin["missing"] else series_study.run_ids[0])
    if pin["method"] == "DELETE" and not pin["missing"]:
        with Session(series_study.engine) as db:
            target = Run(id=uuid4(), workspace_id=DEVELOPMENT_SANDBOX_ID,
                         name="Disposable pinned run", status="completed", timezone="UTC")
            db.add(target)
            db.commit()
            parameters["run_id"] = str(target.id)
    if "{phase_id}" in pin["path"]:
        created = client.post(
            f"/api/runs/{parameters['run_id']}/phases", headers=headers,
            json={"phase_type": "production", "start_time_hours": 0},
        )
        assert created.status_code == 201, created.text
        parameters["phase_id"] = created.json()["result"]["id"]
        headers["Idempotency-Key"] = str(uuid4())
    kwargs = {"path_parameters": parameters, "headers": headers, "query": dict(pin["query"])}
    if pin["body"] is not None:
        body = pin["body"]
        if isinstance(body, dict) and body.get("encoding") == "base64":
            body = base64.b64decode(body["data"])
        kwargs.update(body=body, media_type="application/json")
    case = schema[pin["path"]][pin["method"].lower()].Case(**kwargs)
    check_case(case, client)
