"""Golden-contract requests for run discovery, reads and scoped commands."""

from uuid import uuid4

import pytest
from hypothesis import given
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID, WORKSPACE_ADMIN_USER_ID
from app.models.core import Acquisition
from app.models.domain import (
    DataSource,
    IngestionJob,
    MeasurementChannel,
    Run,
    Species,
)
from app.services.superseded_snapshots import write_channel_snapshot_file
from tests.contract_conformance._harness import (
    authorized_headers,
    cases,
    check_case,
    missing_refusals,
    operations,
    refusal,
    registered,
    schema,
    send,
    settings,
)
from tests.contract_conformance._run_calibrations_cases import (
    CALIBRATION,
    optical_density_metric,
    seed_calibration,
)
from tests.contract_conformance._runs_cases import missing_setup_target
from tests.scientific_closure_fixtures import composition_gas

pytestmark = pytest.mark.integration
OPERATIONS = [
    op for op in operations(tag="runs") if not op.path.endswith("/opening-amounts/{species}")
]
OPENING = {"species": "product", "reason": "Absent at inoculation"}
SOLUTION = {"name": "Feed", "lines": []}
REASON = {"change_reason": "correction"}
EVENT_FILE = {"filename": "events.csv", "content": "VGltZSxFdmVudAowLFN0YXJ0Cg=="}
BODIES = {
    "PUT /api/reference-sets/{set_id}": {"name": "Seed train", "run_ids": [str(uuid4())]},
    "POST /api/runs/{run_id}/quantities": {"action": "recompute", "current_job_id": str(uuid4())},
    "POST /api/runs/{run_id}/quantities/preview": {
        "input": {"source_kind": "measurements", "metric_id": str(uuid4())},
        "output": {"unit_id": str(uuid4())},
        "calculation": {"method": "last:v1"},
    },
    "POST /api/runs/{run_id}/event-import/preview": EVENT_FILE,
    "POST /api/runs/{run_id}/event-import": {
        **EVENT_FILE,
        "columns": {"time": 0, "label": 1, "clock": {"kind": "elapsed", "unit": "h"}},
        "digest": "0" * 64,
    },
    "PATCH /api/runs/{run_id}": {"description": None, **REASON},
    "PUT /api/runs/{run_id}/operation-mode": {"operation_mode": None, **REASON},
    "POST /api/runs/{run_id}/events": {"event_type": ""},
    "PATCH /api/runs/{run_id}/events/{event_id}": {"event_kind": "harvest", **REASON},
    "POST /api/runs/{run_id}/phases": {"phase_type": "production", "start_time_hours": 0},
    "PUT /api/runs/{run_id}/phases/{phase_id}": {"description": None, **REASON},
    "POST /api/runs/{run_id}/seed-links": {"remove": str(uuid4()), **REASON},
    "PUT /api/runs/{run_id}/opening-amounts": OPENING,
    "PUT /api/experiments/{experiment_id}/opening-amounts": OPENING,
    "POST /api/runs/{run_id}/solutions": SOLUTION,
    "PUT /api/runs/{run_id}/solutions/{solution_id}": SOLUTION,
    "POST /api/runs/{run_id}/solutions/{solution_id}/additions": {
        "time_hours": 0,
        "amount": 1,
        "unit": "L",
    },
    "PUT /api/runs/{run_id}/calibrations/{metric_id}": {
        "g_per_l_per_unit": 0.35,
        "note": "Linear factor",
    },
    "PUT /api/runs/{run_id}/ph-calibration": {"buffers": [4, 7]},
    "PUT /api/runs/{run_id}/do-calibration": {"temperature_c": 37, "pressure_atm": 1},
    "PUT /api/runs/{run_id}/gas-source": {"gas": composition_gas()[0]},
    "PUT /api/runs/{run_id}/volume-source": {"source": "controller", "metric_id": str(uuid4())},
}
V2 = {"series_representation": "acquisition-v2"}
QUERIES = {
    "DELETE /api/run-templates/{template_id}": {"digest": "0" * 64},
    "GET /api/runs/{run_id}/quantities/readings": {"analysis_id": str(uuid4())},
    "GET /api/runs/{run_id}/data": V2,
    "DELETE /api/runs/{run_id}": {"change_reason": "cleanup"},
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


def _seed_reference(client, headers, study):
    response = send(
        client,
        headers,
        "POST /api/reference-sets",
        body={"name": "Seed train", "run_ids": [str(study.run_ids[1])]},
    )
    assert response.status_code == 201, response.text
    return response.json()["result"]["id"]


def _run_identifiers(path, study, ids, client, headers):
    if "{set_id}" in path:
        return ids(study, set_id=_seed_reference(client, headers, study))
    if "{template_id}" in path:
        preview = client.get(f"/api/runs/{study.run_ids[0]}/setup", headers=headers).json()
        created = client.post(
            "/api/run-templates",
            headers={**headers, "Idempotency-Key": str(uuid4())},
            json={
                "source": preview["source"],
                "name": "Test",
                "fields": preview["setup"]["fields"],
            },
        )
        return ids(study, template_id=created.json()["result"]["id"])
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

    def not_found(case, response):
        return _names_missing_target(case, response, identifiers, acquisition_ids, series_study)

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
        elif case.method == "DELETE" and "{run_id}" in case.operation.path:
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
        check_case(case, client, prepare=prepare, not_found=not_found)

    @settings
    @given(case=cases(operation, identifiers, missing=True, headers=headers))
    def missing(case):
        case.headers = {**(case.headers or {}), "Idempotency-Key": str(uuid4())}
        check_case(case, client, not_found=not_found)

    @settings
    @given(case=cases(operation, identifiers, invalid_body=True, headers=headers))
    def invalid(case):
        check_case(case, client, invalid_body=True, prepare=prepare, not_found=not_found)

    valid()
    if operation.path_parameters:
        missing()
    if any(body.is_negatable for body in operation.body):
        invalid()


def _names_missing_target(case, response, identifiers, acquisition_ids, study):
    if case.operation.path in ("/api/runs/compare/pca", "/api/runs/compare/metrics"):
        return response.json() == {"detail": {"code": "comparison_runs_not_found"}} and any(
            key not in {str(run) for run in study.run_ids} for key in case.body["run_ids"]
        )
    query = case.query or {}
    if response.json() != {"detail": {"code": "not_found"}}:
        return False
    if any(value == identifiers[name][1] for name, value in (case.path_parameters or {}).items()):
        return True
    if case.operation.path.endswith("/quantities/readings"):
        return "analysis_id" in query
    runs = set(map(str, study.run_ids))
    named_runs = ("/api/reference-sets", "/api/runs/export.xlsx")
    if case.operation.path.startswith(named_runs) and case.method in {"POST", "PUT"}:
        return not runs.issuperset(
            case.body if isinstance(case.body, list) else case.body["run_ids"]
        )
    if case.operation.path.endswith("/seed-links"):
        links = case.body.get("add") or [{}]
        named = {link.get(key) for link in links for key in ("run_id", "source_run_id")} - {None}
        return case.path_parameters["run_id"] not in named or not named <= runs
    if case.method == "POST" and case.operation.path in ("/api/runs", "/api/run-templates"):
        return missing_setup_target(case.body, study)
    if case.operation.path.endswith("/acquisitions"):
        selected = query.get("ids", [])
        selected = selected if isinstance(selected, list) else [selected]
        return any(str(value) not in acquisition_ids for value in selected)
    if case.operation.path.endswith("/opening-amounts") and "check_species" in query:
        with Session(study.engine) as db:
            return db.get(Species, query["check_species"]) is None
    return False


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


@pytest.fixture
def run_requests(series_study, authed_client, principal_factory):
    """Return a workspace admin's client, headers and one real row per run child."""
    actor = principal_factory(
        "admin",
        id=WORKSPACE_ADMIN_USER_ID,
        principal_type="user",
        workspace_id=DEVELOPMENT_SANDBOX_ID,
    )
    client = authed_client(series_study, actor)
    headers = authorized_headers(actor)
    run_id = str(series_study.run_ids[0])

    def created(child, body):
        response = send(
            client,
            headers,
            f"POST /api/runs/{{run_id}}/{child}",
            path={"run_id": run_id},
            body=body,
        )
        assert response.status_code == 201, response.text
        return response.json()["result"]["id"]

    solution_id = _seed_solution(client, run_id, headers)
    rows = {
        "run_id": run_id,
        "set_id": _seed_reference(client, headers, series_study),
        "experiment_id": str(series_study.experiment_id),
        "event_id": created("events", {"event_type": "Harvest"}),
        "phase_id": created("phases", {"phase_type": "production", "start_time_hours": 0}),
        "solution_id": solution_id,
        "addition_id": _seed_addition(client, run_id, solution_id, headers),
        "metric_id": str(optical_density_metric(series_study)),
        "job_id": str(uuid4()),
    }
    return client, headers, rows


def test_compare_metric_list_matches_the_elapsed_plot(series_study, authed_client):
    client = authed_client(series_study)
    headers = authorized_headers(series_study.actor)
    body = {"run_ids": list(map(str, series_study.run_ids))}
    first = body["run_ids"][0]
    created = client.post(
        f"/api/runs/{first}/events",
        headers={**headers, "Idempotency-Key": str(uuid4())},
        json={"event_type": "Inoculation", "event_ts_utc": "2026-01-01T04:00:00Z"},
    )
    assert created.status_code == 201, created.text
    catalog = send(client, headers, "POST /api/runs/compare/metrics", body=body)
    plotted = send(
        client, headers, "POST /api/runs/compare", body={**body, **V2, "event_anchor_kind": None}
    )
    assert catalog.status_code == plotted.status_code == 200
    assert catalog.json()["metrics"]
    events = catalog.json()["events"][first]
    assert any(event["event_kind"] == "inoculation" and event["event_ts_utc"] for event in events)
    assert catalog.json() == {key: plotted.json()[key] for key in ("metrics", "events", "runs")}


def test_seed_transfer_appears_in_workspace_links(series_study, authed_client):
    client = authed_client(series_study)
    headers = authorized_headers(series_study.actor)
    path = {"run_id": str(series_study.run_ids[0])}
    added = send(
        client,
        headers,
        "POST /api/runs/{run_id}/seed-links",
        path=path,
        body={"add": [{**path, "bank": "Vial A"}], **REASON},
    )
    assert added.status_code == 200, added.text
    read = send(client, headers, "GET /api/seed-links")
    assert read.status_code == 200, read.text
    (link,) = read.json()["links"]
    assert (link["run_id"], link["bank"]) == (path["run_id"], "Vial A")


def test_run_requests_for_a_missing_row_answer_not_found(run_requests):
    client, headers, rows = run_requests
    seed_calibration(client, rows, headers)
    addressed = [operation for operation in OPERATIONS if operation.path_parameters]
    answers = missing_refusals(client, headers, addressed, rows, BODIES, QUERIES)
    declared = ("PUT /api/runs/{run_id}/calibrations/{metric_id}", "metric_id")
    assert answers.pop(declared) == (422, "calibration_invalid")
    for route, query in (
        ("acquisitions", {"ids": [str(uuid4())]}),
        ("opening-amounts", {"check_species": ""}),
    ):
        answers[route] = refusal(
            send(client, headers, f"GET /api/runs/{{run_id}}/{route}", path=rows, query=query)
        )

    assert answers == dict.fromkeys(answers, (404, "not_found"))


REFUSALS = [
    (
        "GET /api/runs/summary",
        {"ids": [str(uuid4())], "columns": ""},
        (422, "invalid_run_summary_request"),
    ),
    (
        "GET /api/runs/{run_id}/acquisitions",
        {"ids": [str(uuid4())], "offset": 2},
        (422, "invalid_response_input_selection"),
    ),
    (
        "GET /api/runs/{run_id}/data",
        {**V2, "catalog": "0" * 64},
        (409, "run_data_revision_mismatch"),
    ),
    ("GET /api/runs/{run_id}/data", {**V2, "rev": "x"}, (422, "invalid_data_revision")),
    ("GET /api/runs/{run_id}/data", {**V2, "quality": "z"}, (422, "invalid_quality_filter")),
    ("GET /api/runs/{run_id}/data", {**V2, "quality": ""}, (422, "invalid_quality_filter")),
    ("GET /api/runs/{run_id}/data", {**V2, "metrics": ""}, (422, "invalid_metric_filter")),
    ("GET /api/runs/{run_id}/export", {"include": ""}, (422, "invalid_export_components")),
]


def test_run_refusals_conform(run_requests):
    client, headers, rows = run_requests
    for key, query, expected in REFUSALS:
        assert refusal(send(client, headers, key, path=rows, query=query)) == expected, query

    event = "PATCH /api/runs/{run_id}/events/{event_id}"
    assert refusal(send(client, headers, event, path=rows, body=BODIES[event])) == (
        428,
        "precondition_required",
    )
    phase = "PUT /api/runs/{run_id}/phases/{phase_id}"
    for change in (
        {"start_time_hours": None},
        {"end_time_hours": -1},
        {"end_event_id": str(uuid4())},
    ):
        response = send(client, headers, phase, path=rows, body={**change, **REASON})
        assert refusal(response) == (422, "invalid_process_phase"), change
    cleared = send(client, headers, phase, path=rows, body={"phase_type": None, **REASON})
    assert cleared.status_code == 422
