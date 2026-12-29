"""Golden-contract requests for run discovery, reads and scoped commands."""

from functools import partial
from uuid import uuid4

import pytest
from hypothesis import given
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID, WORKSPACE_ADMIN_USER_ID
from app.models.core import Acquisition
from app.models.domain import DataSource, IngestionJob, MeasurementChannel, Run, Species
from app.services.superseded_snapshots import write_channel_snapshot_file
from tests.contract_conformance._harness import (
    assert_nul_refused,
    authorized_headers,
    cases,
    check_case,
    operation_key,
    operations,
    registered,
    schema,
    settings,
)
from tests.contract_conformance._run_calibrations_cases import (
    CALIBRATION,
    optical_density_metric,
    seed_calibration,
)
from tests.contract_conformance._run_calibrations_cases import PINS as CALIBRATION_PINS
from tests.contract_conformance._runs_cases import PINS as RESPONSE_PINS
from tests.contract_conformance._runs_invalid_cases import PINS as INVALID_BODY_PINS
from tests.contract_conformance._runs_nul_cases import PINS as NUL_PINS
from tests.scientific_closure_fixtures import composition_gas

GAS_COMPOSITION, _ = composition_gas()
PINS = sorted(
    [
        *RESPONSE_PINS,
        *NUL_PINS,
        *INVALID_BODY_PINS,
        *CALIBRATION_PINS,
        {
            "id": "runs-75",
            "method": "GET",
            "path": "/api/runs/facets",
            "query": [["scale_l_min", 1], ["scale_l_max", 0]],
            "body": None,
            "status": 422,
            "response": {
                "detail": {
                    "code": "invalid_run_filter",
                    "message": "scale_l_min must be less than or equal to scale_l_max",
                }
            },
            "missing": False,
        },
        {
            "id": "runs-77",
            "method": "PUT",
            "path": "/api/runs/{run_id}/phases/{phase_id}",
            "query": [],
            "body": {"metadata": {"\x00": None}, "change_reason": "correction"},
            "location": ["body", "metadata", "\x00"],
            "missing": False,
        },
        {
            "id": "runs-96",
            "method": "PATCH",
            "path": "/api/runs/{run_id}/events/{event_id}",
            "query": [],
            "body": {"event_kind": "harvest", "change_reason": "correction"},
            "status": 428,
            "response": {"detail": {"code": "precondition_required"}},
            "missing": False,
        },
        {
            "id": "runs-97",
            "method": "PATCH",
            "path": "/api/runs/{run_id}/events/{event_id}",
            "query": [],
            "body": {"event_kind": "harvest", "change_reason": "correction"},
            "status": 404,
            "response": {"detail": {"code": "not_found"}},
            "missing": False,
            "missing_event": True,
        },
        *[
            {
                "id": f"runs-{number}",
                "method": method,
                "path": path,
                "query": [],
                "body": body,
                "status": 404,
                "response": {"detail": {"code": "not_found"}},
                "missing": True,
            }
            for number, method, path, body in (
                (98, "GET", "/api/runs/{run_id}/gas-series", None),
                (99, "GET", "/api/runs/{run_id}/gas-source", None),
                (100, "GET", "/api/runs/{run_id}/ph-calibration", None),
                (101, "GET", "/api/runs/{run_id}/opening-amounts", None),
                (
                    102,
                    "PUT",
                    "/api/runs/{run_id}/opening-amounts",
                    {"species": "product", "reason": "Absent at inoculation"},
                ),
                (
                    103,
                    "PUT",
                    "/api/experiments/{experiment_id}/opening-amounts",
                    {"species": "product", "reason": "Absent at inoculation"},
                ),
                (105, "PUT", "/api/runs/{run_id}/gas-source", {"gas": GAS_COMPOSITION}),
                (106, "PUT", "/api/runs/{run_id}/ph-calibration", {"buffers": [4, 7]}),
                (107, "GET", "/api/runs/{run_id}/do-calibration", None),
                (
                    108,
                    "PUT",
                    "/api/runs/{run_id}/do-calibration",
                    {"temperature_c": 37, "pressure_atm": 1},
                ),
                (109, "GET", "/api/runs/{run_id}/superseded-snapshots/{job_id}", None),
            )
        ],
        {
            "id": "runs-104",
            "method": "GET",
            "path": "/api/runs/{run_id}/opening-amounts",
            "query": [["check_species", ""]],
            "body": None,
            "status": 404,
            "response": {"detail": {"code": "not_found"}},
            "missing": False,
            "missing_species": True,
        },
    ],
    key=lambda pin: int(pin["id"].split("-")[1]),
)

pytestmark = pytest.mark.integration
OPERATIONS = [
    op for op in operations(tag="runs") if not op.path.endswith("/opening-amounts/{species}")
]
VALIDATION_PINS = {
    "runs-08",
    "runs-26",
    "runs-37",
    "runs-41",
    "runs-50",
    "runs-67",
    "runs-70",
    "runs-79",
    *(pin["id"] for pin in PINS if "location" in pin),
    *(pin["id"] for pin in INVALID_BODY_PINS),
}


def _seed_solution(client, run_id, headers):
    created = client.post(
        f"/api/runs/{run_id}/solutions",
        headers={**headers, "Idempotency-Key": str(uuid4())},
        json={"name": f"Conformance stock {uuid4()}", "lines": []},
    )
    assert created.status_code == 201, created.text
    return created.json()["result"]["id"]


def _seed_addition(client, run_id, solution_id, headers):
    created = client.post(
        f"/api/runs/{run_id}/solutions/{solution_id}/additions",
        headers={**headers, "Idempotency-Key": str(uuid4())},
        json={"time_hours": 0, "amount": 1, "unit": "L"},
    )
    assert created.status_code == 201, created.text
    return created.json()["result"]["id"]


def _seed_superseded_snapshot(study):
    with Session(study.engine) as db:
        source = (
            db.query(DataSource)
            .filter(
                DataSource.workspace_id == DEVELOPMENT_SANDBOX_ID,
                DataSource.run_id == study.run_ids[0],
            )
            .first()
        )
        assert source is not None
        channels = (
            db.query(MeasurementChannel)
            .filter(MeasurementChannel.data_source_id == source.id)
            .all()
        )
        job_id = uuid4()
        meta, _ = write_channel_snapshot_file(
            workspace_id=DEVELOPMENT_SANDBOX_ID,
            job_id=job_id,
            channels=channels,
            parser_version=source.parser_version,
        )
        db.add(
            IngestionJob(
                id=job_id,
                data_source_id=source.id,
                status="superseded",
                superseded_snapshot_storage_key=meta.storage_key,
                superseded_snapshot_sha256=meta.sha256,
                superseded_snapshot_bytes=meta.byte_size,
                superseded_snapshot_row_count=meta.row_count,
                superseded_snapshot_format=meta.format,
                superseded_snapshot_parser_version=meta.parser_version,
                superseded_snapshot_source_profile_revision=meta.source_profile_revision,
            )
        )
        db.commit()
    return str(job_id)


def _run_identifiers(path, study, ids, client, headers):
    if "{event_id}" not in path:
        return ids(study)
    created = client.post(
        f"/api/runs/{study.run_ids[0]}/events",
        headers={**headers, "Idempotency-Key": str(uuid4())},
        json={"event_type": "Harvest"},
    )
    assert created.status_code == 201, created.text
    return ids(study, event_id=created.json()["result"]["id"])


@pytest.mark.conformance_sweep
@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS])
def test_runs(
    operation, series_study, authed_client, ids, principal_factory, monkeypatch, tmp_path
):
    actor = principal_factory(
        "admin",
        id=WORKSPACE_ADMIN_USER_ID,
        principal_type="user",
        workspace_id=DEVELOPMENT_SANDBOX_ID,
    )
    client = authed_client(series_study, actor)
    headers = authorized_headers(actor)
    identifiers = _run_identifiers(operation.path, series_study, ids, client, headers)
    if operation.path == CALIBRATION:
        identifiers.update(ids(series_study, metric_id=optical_density_metric(series_study)))
    if any(parameter.name == "phase_id" for parameter in operation.path_parameters):
        phase = client.post(
            f"/api/runs/{series_study.run_ids[0]}/phases",
            headers={**headers, "Idempotency-Key": str(uuid4())},
            json={"phase_type": "production", "start_time_hours": 0},
        )
        assert phase.status_code == 201, phase.text
        identifiers.update(ids(series_study, phase_id=phase.json()["result"]["id"]))
    if "{solution_id}" in operation.path:
        solution_id = _seed_solution(client, series_study.run_ids[0], headers)
        identifiers.update(ids(series_study, solution_id=solution_id))
        if "{addition_id}" in operation.path:
            addition_id = _seed_addition(client, series_study.run_ids[0], solution_id, headers)
            identifiers.update(ids(series_study, solution_id=solution_id, addition_id=addition_id))
    if "{job_id}" in operation.path:
        monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
        identifiers.update(ids(series_study, job_id=_seed_superseded_snapshot(series_study)))

    acquisition_ids = set()
    if operation.path == "/api/runs/{run_id}/acquisitions":
        with Session(series_study.engine) as db:
            acquisition_ids = {
                str(row.id)
                for row in db.query(Acquisition).filter(
                    Acquisition.run_id == series_study.run_ids[0],
                )
            }
    known = _known(identifiers, acquisition_ids, series_study)

    not_found = partial(
        _not_found, identifiers=identifiers, study=series_study, acquisition_ids=acquisition_ids
    )

    def prepare(case, client):
        case.headers = {**(case.headers or {}), "Idempotency-Key": str(uuid4())}
        if case.method == "DELETE" and "{addition_id}" in case.operation.path:
            case.path_parameters["addition_id"] = _seed_addition(
                client, case.path_parameters["run_id"], case.path_parameters["solution_id"], headers
            )
        elif case.method == "DELETE" and "{solution_id}" in case.operation.path:
            case.path_parameters["solution_id"] = _seed_solution(
                client, case.path_parameters["run_id"], headers
            )
        elif case.method == "DELETE" and case.operation.path == CALIBRATION:
            seed_calibration(client, case.path_parameters, headers)
        elif case.method == "DELETE":
            with Session(series_study.engine) as db:
                target = Run(
                    id=uuid4(),
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    name="Disposable conformance run",
                    status="completed",
                    timezone="UTC",
                )
                db.add(target)
                db.commit()
                case.path_parameters["run_id"] = str(target.id)

    @settings
    @given(case=cases(operation, identifiers, headers=headers))
    def valid(case):
        check_case(case, client, prepare=prepare, known=known, not_found=not_found)

    @settings
    @given(case=cases(operation, identifiers, missing=True, headers=headers))
    def missing(case):
        case.headers = {**(case.headers or {}), "Idempotency-Key": str(uuid4())}
        check_case(case, client, known=known, not_found=not_found)

    @settings
    @given(case=cases(operation, identifiers, invalid_body=True, headers=headers))
    def invalid(case):
        check_case(
            case, client, invalid_body=True, prepare=prepare, known=known, not_found=not_found
        )

    valid()
    if operation.path_parameters:
        missing()
    if any(body.is_negatable for body in operation.body):
        invalid()


def _not_found(case, response, *, identifiers, study, acquisition_ids=()):
    return any(
        _matches_pin(pin, case, response, identifiers, acquisition_ids, study)
        for pin in PINS
        if pin.get("status") == 404
    )


def _matches_pin(pin, case, response, identifiers, acquisition_ids, study):
    if operation_key(case.operation) != pin["method"] + " " + pin["path"]:
        return False
    if response.status_code != pin["status"]:
        return False
    parameters = case.path_parameters or {}
    parent = "experiment_id" if "{experiment_id}" in pin["path"] else "run_id"
    if pin["missing"] and parameters.get(parent) != identifiers[parent][1]:
        return False
    if pin.get("missing_event") and parameters.get("event_id") != identifiers["event_id"][1]:
        return False
    if pin.get("missing_species"):
        species = (case.query or {}).get("check_species")
        with Session(study.engine) as db:
            if species is None or db.get(Species, species) is not None:
                return False
    if pin.get("missing_acquisition"):
        if parameters.get("run_id") != identifiers["run_id"][0]:
            return False
        selected = (case.query or {}).get("ids", [])
        selected = selected if isinstance(selected, list) else [selected]
        if not selected or not any(str(value) not in acquisition_ids for value in selected):
            return False
    body = response.json()
    expected = pin["response"]
    if pin["status"] == 409:
        return body.get("detail", {}).get("code") == expected["detail"]["code"]
    return body == expected


def _known(identifiers, acquisition_ids, study):
    return tuple(
        (
            pin["failure_class"],
            lambda case, response, pin=pin: _matches_pin(
                pin, case, response, identifiers, acquisition_ids, study
            ),
        )
        for pin in PINS
        if "issue" in pin and pin["id"] not in VALIDATION_PINS
    )


@pytest.mark.parametrize(
    "group_by,include_members", [("run", False), ("treatment", False), ("treatment", True)]
)
def test_compare_response_conforms(group_by, include_members, series_study, authed_client):
    actor = series_study.actor
    client = authed_client(series_study)
    case = schema["/api/runs/compare"]["post"].Case(
        headers=authorized_headers(actor),
        body={
            "series_representation": "acquisition-v2",
            "run_ids": list(map(str, series_study.run_ids)),
            "group_by": group_by,
            "include_members": include_members,
            "event_anchor_kind": None,
            "at_times": [{"metric_code": "glucose", "requested_hours": 0}],
        },
        media_type="application/json",
    )
    response = check_case(case, client)
    assert response.status_code == 200, response.text


@pytest.mark.parametrize(
    "pin",
    [
        pytest.param(
            pin,
            id=pin["id"],
            marks=pytest.mark.xfail(
                strict=True,
                reason=f"#{pin['issue']} contract-conformance {pin['failure_class']}: {pin['method']} {pin['path']}",
            )
            if "issue" in pin and pin["id"] not in VALIDATION_PINS
            else (),
        )
        for pin in PINS
    ],
)
def test_pin_runs(pin, series_study, authed_client, ids, principal_factory):
    actor = principal_factory(
        "admin",
        id=WORKSPACE_ADMIN_USER_ID,
        principal_type="user",
        workspace_id=DEVELOPMENT_SANDBOX_ID,
    )
    client = authed_client(series_study, actor)
    headers = {**authorized_headers(actor), "Idempotency-Key": str(uuid4())}
    identifiers = _run_identifiers(pin["path"], series_study, ids, client, headers)
    parameters = {}
    for parent in ("run_id", "experiment_id"):
        if f"{{{parent}}}" in pin["path"]:
            parameters[parent] = identifiers[parent][int(pin["missing"])]
    if "{event_id}" in pin["path"]:
        parameters["event_id"] = identifiers["event_id"][int(pin.get("missing_event", False))]
    if pin["method"] == "DELETE" and not pin["missing"]:
        with Session(series_study.engine) as db:
            target = Run(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                name="Disposable pinned run",
                status="completed",
                timezone="UTC",
            )
            db.add(target)
            db.commit()
            parameters["run_id"] = str(target.id)
    if "{phase_id}" in pin["path"]:
        created = client.post(
            f"/api/runs/{series_study.run_ids[0]}/phases",
            headers=headers,
            json={"phase_type": "production", "start_time_hours": 0, **pin.get("phase_seed", {})},
        )
        assert created.status_code == 201, created.text
        parameters["phase_id"] = created.json()["result"]["id"]
        headers["Idempotency-Key"] = str(uuid4())
    if "{solution_id}" in pin["path"]:
        parameters["solution_id"] = str(uuid4())
    if "{addition_id}" in pin["path"]:
        parameters["addition_id"] = str(uuid4())
    if "{job_id}" in pin["path"]:
        parameters["job_id"] = str(uuid4())
    if pin["path"] == CALIBRATION:
        parameters["metric_id"] = str(uuid4())
    kwargs = {"path_parameters": parameters, "headers": headers, "query": dict(pin["query"])}
    if pin["body"] is not None:
        kwargs.update(body=pin["body"], media_type="application/json")
    case = schema[pin["path"]][pin["method"].lower()].Case(**kwargs)
    response = check_case(
        case,
        client,
        invalid_body=pin in INVALID_BODY_PINS,
        not_found=partial(_not_found, identifiers=identifiers, study=series_study)
        if pin.get("status") == 404 and "issue" not in pin
        else None,
    )
    if pin["id"] in VALIDATION_PINS:
        assert response.status_code == 422
    elif "issue" not in pin and pin["id"] == "runs-15":
        detail = response.json()["detail"]
        assert len(detail.pop("current_catalog_fingerprint")) == 64
        assert (response.status_code, detail) == (
            409,
            {
                "code": "run_data_revision_mismatch",
                "current_data_revision": "0",
            },
        )
    elif "issue" not in pin:
        assert (response.status_code, response.json()) == (pin["status"], pin["response"])
    if "location" in pin:
        assert_nul_refused(response, *pin["location"])
