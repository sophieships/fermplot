"""Golden-contract requests for run discovery, reads and scoped commands."""

import base64

from uuid import uuid4

import pytest
from hypothesis import given
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID, WORKSPACE_ADMIN_USER_ID
from app.models.core import Acquisition
from app.models.domain import Run
from app.services.run_discovery import DISCOVERY_STRING_FIELDS
from app.core.null_text import nul_location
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

from tests.contract_conformance._runs_cases import PINS as RESPONSE_PINS
from tests.contract_conformance._runs_invalid_cases import PINS as INVALID_BODY_PINS

PINS = sorted([
    *RESPONSE_PINS, *INVALID_BODY_PINS,
    {'id': 'runs-75', 'method': 'GET', 'path': '/api/runs/facets', 'query': [['scale_l_min', 1], ['scale_l_max', 0]], 'body': None, 'status': 422, 'response': {'detail': 'scale_l_min must be less than or equal to scale_l_max'}, 'missing': False, 'issue': 1667, 'failure_class': 'body-schema'},
    {'id': 'runs-76', 'method': 'POST', 'path': '/api/runs/{run_id}/events', 'query': [], 'body': {'event_type': '000000000000000000000000000000000000000000000000000'}, 'status': 500, 'response': 'Internal Server Error', 'missing': False, 'issue': 1676, 'failure_class': 'server-error'},
    {'id': 'runs-77', 'method': 'PUT', 'path': '/api/runs/{run_id}/phases/{phase_id}', 'query': [], 'body': {'metadata': {'\x00': None}}, 'status': 500, 'response': 'Internal Server Error', 'missing': False, 'issue': 1698, 'failure_class': 'server-error'},
], key=lambda pin: int(pin["id"].split("-")[1]))

pytestmark = pytest.mark.integration
OPERATIONS = operations(tag="runs")
VALIDATION_PINS = {"runs-08", "runs-26", "runs-37", "runs-41", "runs-50", "runs-67", "runs-70"}


@pytest.mark.conformance_sweep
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
            trigger = "\x00" in (case.query or {}).get("reason", "")
        elif pin["query"] and pin["query"][0][0] in DISCOVERY_STRING_FIELDS:
            trigger = any(nul_location((case.query or {}).get(field)) is not None for field in DISCOVERY_STRING_FIELDS)
        elif pin["id"] in ("runs-67", "runs-69", "runs-70", "runs-71"):
            trigger = nul_location((case.query or {}).get(pin["query"][0][0])) is not None
        elif pin["id"] == "runs-74":
            trigger = (nul_location((case.query or {}).get("search")) is not None
                       and response.headers.get("content-type", "").startswith("text/plain"))
        elif pin["id"] in ("runs-43", "runs-49", "runs-77"):
            metadata = case.body.get("metadata") if isinstance(case.body, dict) else None
            trigger = isinstance(metadata, dict) and nul_location(metadata) is not None
        elif pin["id"] in ("runs-53", "runs-76"):
            field, maximum = ("time_source", 20) if pin["id"] == "runs-53" else ("event_type", 50)
            value = case.body.get(field) if isinstance(case.body, dict) else None
            trigger = isinstance(value, str) and len(value) > maximum
        else:
            field = next(key for key, value in pin["body"].items() if isinstance(value, str) and "\x00" in value)
            trigger = isinstance(case.body, dict) and isinstance(case.body.get(field), str) and "\x00" in case.body[field]
        return trigger and response.text == pin["response"]

    if pin["id"] == "runs-75":
        query = case.query or {}
        if ("scale_l_min" not in query or "scale_l_max" not in query
                or float(query["scale_l_min"]) <= float(query["scale_l_max"])):
            return False
    body = response.json()
    expected = pin["response"]
    if pin["failure_class"] == "accepts-invalid":
        if pin["id"] in ("runs-72", "runs-78"):
            invalid_value = isinstance(case.body, dict) and any(
                isinstance(case.body.get(field), bool)
                for field in ("start_time_hours", "end_time_hours")
            )
        else:
            invalid_value = isinstance(case.body, dict) and any(
                isinstance(case.body.get(field), (int, float))
                and not isinstance(case.body[field], bool)
                for field in ("start_ts_utc", "end_ts_utc")
            )
        operation = "run.phase.create" if pin["id"] == "runs-78" else "run.phase.update"
        return (invalid_value
                and body.get("operation") == operation and body.get("status_code") == pin["status"]
                and body.get("result", {}).get("kind") == "process_phase"
                and (pin["id"] == "runs-78"
                     or body["result"].get("id") == (case.path_parameters or {}).get("phase_id")))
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
        if pin["id"] not in VALIDATION_PINS
        for cls in (("server-error", "undeclared-status") if pin["status"] == 500 else
                    (pin["failure_class"],))
    )


@pytest.mark.parametrize("pin", [
    pytest.param(pin, id=pin["id"], marks=() if pin["id"] in {
        "runs-11", "runs-29", "runs-32", "runs-38", "runs-39", "runs-40", "runs-43",
        "runs-44", "runs-46", "runs-47", "runs-49", "runs-51", "runs-52", "runs-56",
        "runs-57", "runs-61", "runs-62", "runs-64", "runs-65", "runs-67", "runs-68",
        "runs-69", "runs-70", "runs-71", "runs-74", "runs-77",
    } else pytest.mark.xfail(
        strict=True, reason=f"#{pin['issue']} contract-conformance {pin['failure_class']}: {pin['method']} {pin['path']}",
    ) if pin["id"] not in VALIDATION_PINS else ()) for pin in PINS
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
            f"/api/runs/{series_study.run_ids[0]}/phases", headers=headers,
            json={"phase_type": "production", "start_time_hours": 0, **pin.get("phase_seed", {})},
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
    response = check_case(case, client, invalid_body=pin["failure_class"] == "accepts-invalid")
    if pin["id"] in VALIDATION_PINS:
        assert response.status_code == 422
