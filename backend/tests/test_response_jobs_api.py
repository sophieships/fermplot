"""Response authoring, recompute admission, cancellation and scientific read APIs."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    AuditLog,
    CommandReceipt,
    ExperimentChange,
    ExperimentResponseSpecVersion,
    MeasurementType,
    ResponseJob,
    ResponseJobBatch,
    Run,
    Unit,
)
from app.services import scientific_admission
from app.workers.response_control import finalize_attempt

from tests.planning_fixtures import _transition
from tests.response_fixtures import (
    _activate_plan,
    _claim,
    _etag,
    _experiment_with_runs,
    _put_responses,
    _queued_jobs,
    _recompute,
    _spec,
    _versions,
    responses as responses,
)

pytestmark = pytest.mark.integration


def _counts(engine):
    with Session(engine) as db:
        return tuple(db.query(model).count() for model in (ResponseJobBatch, ResponseJob, CommandReceipt, AuditLog))


def test_response_authoring_pins_versions_enforces_one_primary_and_moves_the_right_counters(responses):
    client, engine, _, catalogue = responses
    experiment_id, _, _ = _experiment_with_runs(client, engine)
    detail = client.get(f"/api/experiments/{experiment_id}").json()
    assert (detail["record_revision"], detail["context_revision"]) == ("1", "1")
    body = {"responses": [
        {"label": "Titer", "position": 1, "is_primary": True, "objective": "maximize", "spec": _spec(catalogue)},
        {"label": "Floor", "position": 2, "objective": "target", "target_value": "1.5", "spec": _spec(catalogue, "min:v1")},
    ]}
    original_etag = _etag(client, experiment_id)
    first = _put_responses(client, experiment_id, body, key="responses-create", etag=original_etag)
    assert first.status_code == 200, first.text
    assert first.json()["result"] == {"kind": "experiment", "id": str(experiment_id), "record_revision": "2", "context_revision": "2"}
    replay = _put_responses(client, experiment_id, body, key="responses-create", etag=original_etag)
    assert replay.json() == first.json() and replay.headers["Command-Replayed"] == "true"
    versions = _versions(client, experiment_id)
    assert versions["Titer"]["is_primary"] and versions["Titer"]["active_spec"]["version"] == 1
    assert versions["Floor"]["target_value"] == "1.5"
    assert versions["Titer"]["active_spec"]["spec"]["selection"]["quality"] == ["good"]
    titer_id = versions["Titer"]["id"]
    relabel = _put_responses(client, experiment_id, {"responses": [{"id": titer_id, "label": "Titer (day 14)"}]})
    assert relabel.status_code == 200, relabel.text
    assert (relabel.json()["result"]["record_revision"], relabel.json()["result"]["context_revision"]) == ("3", "2")
    assert _versions(client, experiment_id)["Titer (day 14)"]["active_spec"]["version"] == 1
    respec = _put_responses(client, experiment_id, {"responses": [{"id": titer_id, "spec": _spec(catalogue, "last:v1")}]})
    assert respec.status_code == 200, respec.text
    assert (respec.json()["result"]["record_revision"], respec.json()["result"]["context_revision"]) == ("4", "3")
    respec_read = _versions(client, experiment_id)["Titer (day 14)"]["active_spec"]
    assert (respec_read["version"], respec_read["method"]) == (2, "last:v1")
    noop = _put_responses(client, experiment_id, {"responses": [{"id": titer_id, "spec": _spec(catalogue, "last:v1")}]})
    assert noop.status_code == 200 and noop.json()["result"]["record_revision"] == "4"
    two_primaries = _put_responses(client, experiment_id, {"responses": [{"id": versions["Floor"]["id"], "is_primary": True}]})
    assert two_primaries.status_code == 422
    assert two_primaries.json()["detail"]["errors"] == [{"pointer": "/responses", "code": "multiple_primary_responses"}]
    orphaning = _put_responses(client, experiment_id, {"responses": [{"id": titer_id, "retire": True}]})
    assert orphaning.status_code == 422
    assert orphaning.json()["detail"]["errors"][0]["code"] == "primary_response_required"
    swap = _put_responses(client, experiment_id, {"responses": [
        {"id": titer_id, "retire": True}, {"id": versions["Floor"]["id"], "is_primary": True},
    ]})
    assert swap.status_code == 200, swap.text
    remaining = _versions(client, experiment_id)
    assert set(remaining) == {"Floor"} and remaining["Floor"]["is_primary"]
    with Session(engine) as db:
        assert db.query(ExperimentResponseSpecVersion).count() == 3
        with pytest.raises(IntegrityError, match="immutable"):
            db.execute(text("UPDATE experiment_response_spec_versions SET spec = '{}'::jsonb"))
        db.rollback()
        assert db.query(ExperimentChange).filter_by(experiment_id=experiment_id).count() == 5


def test_recompute_needs_an_active_current_plan_and_eligible_selection_then_queues_all_or_nothing(responses):
    client, engine, _, catalogue = responses
    experiment_id, run_ids, unhomed = _experiment_with_runs(client, engine)
    created = _put_responses(client, experiment_id, {"responses": [
        {"label": "Titer", "position": 1, "is_primary": True, "spec": _spec(catalogue)},
    ]})
    assert created.status_code == 200, created.text
    version_id = _versions(client, experiment_id)["Titer"]["active_spec"]["id"]
    selection = {"run_ids": [str(run) for run in run_ids], "spec_version_ids": [version_id]}
    inactive = _recompute(client, experiment_id, selection)
    assert inactive.status_code == 409 and inactive.json()["detail"]["code"] == "pilot_plan_inactive"
    registration_id = _activate_plan(engine, catalogue)
    foreign = _recompute(client, experiment_id, {**selection, "run_ids": [str(unhomed)]})
    assert foreign.status_code == 409
    assert foreign.json()["detail"]["errors"] == [{"pointer": "/run_ids/0", "code": "run_not_in_study"}]
    hidden = _recompute(client, experiment_id, {**selection, "run_ids": [str(uuid4())]})
    assert hidden.status_code == 404
    assert _recompute(client, experiment_id, selection, etag=False).status_code == 428
    stale = _recompute(client, experiment_id, selection, etag='"experiment:%s:1"' % experiment_id)
    assert stale.status_code == 412 and stale.json()["detail"]["code"] == "precondition_failed"
    before = _counts(engine)
    admitted = _recompute(client, experiment_id, selection, key="recompute-01")
    assert admitted.status_code == 202, admitted.text
    result = admitted.json()["result"]
    assert result["kind"] == "response_job_batch" and result["record_revision"] == "2"
    assert admitted.headers["Command-Receipt-ID"]
    assert _counts(engine) == (before[0] + 1, before[1] + 2, before[2] + 1, before[3] + 1)
    replay = _recompute(client, experiment_id, selection, key="recompute-01")
    assert replay.status_code == 202 and replay.json() == admitted.json()
    assert replay.headers["Command-Replayed"] == "true"
    assert _counts(engine)[:2] == (before[0] + 1, before[1] + 2)
    mismatch = _recompute(client, experiment_id, {**selection, "run_ids": selection["run_ids"][:1]}, key="recompute-01")
    assert mismatch.status_code == 409 and mismatch.json()["detail"]["code"] == "idempotency_key_mismatch"
    listed = client.get(f"/api/experiments/{experiment_id}/response-jobs?batch_id={result['id']}")
    assert listed.status_code == 200 and listed.json()["total"] == 2
    job = listed.json()["jobs"][0]
    assert job["state"] == "queued" and job["etag"] == f'"response_job:{job["id"]}:0"'
    assert not {"backend_pid", "child_pid", "host_boot_id", "token", "api_key_fingerprint"} & set(job)
    detail = client.get(f"/api/response-jobs/{job['id']}")
    assert detail.headers["ETag"] == job["etag"] and detail.headers["Cache-Control"] == "private, no-store"
    with Session(engine) as db:
        stored = db.get(ResponseJob, UUID(job["id"]))
        assert stored.plan_registration_id == registration_id and stored.credential_kind == "development"
        assert db.query(ExperimentChange).filter_by(experiment_id=experiment_id).count() == 2
    respec = _put_responses(client, experiment_id, {"responses": [
        {"id": _versions(client, experiment_id)["Titer"]["id"], "spec": _spec(catalogue, "min:v1")},
    ]})
    assert respec.status_code == 200, respec.text
    stale_version = _recompute(client, experiment_id, selection)
    assert stale_version.status_code == 409
    assert stale_version.json()["detail"]["errors"] == [{"pointer": "/spec_version_ids/0", "code": "response_version_stale"}]


def test_queue_capacity_refuses_the_whole_request_and_plan_coverage_is_checked_per_version(responses, monkeypatch):
    client, engine, _, catalogue = responses
    experiment_id, run_ids, _ = _experiment_with_runs(client, engine, runs=3)
    _activate_plan(engine, catalogue)
    other_unit_id = uuid4()
    with Session(engine) as db:
        db.add(Unit(id=other_unit_id, symbol="mg/L-synthetic", name="synthetic milligrams", unit_type="test"))
        db.commit()
    unapproved = {**_spec(catalogue), "output": {"unit_id": str(other_unit_id)}}
    _activate_plan(engine, catalogue)
    created = _put_responses(client, experiment_id, {"responses": [
        {"label": "Titer", "position": 1, "is_primary": True, "spec": _spec(catalogue)},
        {"label": "Other unit", "position": 2, "spec": unapproved},
    ]})
    assert created.status_code == 200, created.text
    versions = _versions(client, experiment_id)
    approved, unapproved_version = versions["Titer"]["active_spec"]["id"], versions["Other unit"]["active_spec"]["id"]
    runs = [str(run) for run in run_ids]
    refused = _recompute(client, experiment_id, {"run_ids": runs, "spec_version_ids": [approved, unapproved_version]})
    assert refused.status_code == 409
    assert refused.json()["detail"]["errors"] == [{"pointer": "/spec_version_ids/1", "code": "output_conversion_not_approved"}]
    monkeypatch.setattr(scientific_admission, "QUEUE_LIMIT_PER_WORKSPACE", 2)
    before = _counts(engine)
    too_many = _recompute(client, experiment_id, {"run_ids": runs, "spec_version_ids": [approved]})
    assert too_many.status_code == 409
    assert too_many.json()["detail"] == {
        "code": "queue_capacity_exceeded", "queued": 0, "available": 2, "requested": 3,
        "instruction": "select fewer runs or responses",
    }
    assert _counts(engine)[:2] == before[:2]
    partial = _recompute(client, experiment_id, {"run_ids": runs[:2], "spec_version_ids": [approved]})
    assert partial.status_code == 202, partial.text
    exhausted = _recompute(client, experiment_id, {"run_ids": runs[2:], "spec_version_ids": [approved]})
    assert exhausted.status_code == 409 and exhausted.json()["detail"]["available"] == 0


def test_cancellation_uses_the_job_etag_is_a_terminal_noop_and_survives_a_disabled_feature(responses, monkeypatch):
    client, engine, _, catalogue = responses
    experiment_id, run_ids, _ = _experiment_with_runs(client, engine)
    _activate_plan(engine, catalogue)
    _put_responses(client, experiment_id, {"responses": [{"label": "Titer", "position": 1, "is_primary": True, "spec": _spec(catalogue)}]})
    version_id = _versions(client, experiment_id)["Titer"]["active_spec"]["id"]
    admitted = _recompute(client, experiment_id, {"run_ids": [str(run) for run in run_ids], "spec_version_ids": [version_id]})
    assert admitted.status_code == 202, admitted.text
    jobs = client.get(f"/api/experiments/{experiment_id}/response-jobs").json()["jobs"]
    first, second = jobs[0], jobs[1]
    cancel = lambda job, etag, key=None: client.post(  # noqa: E731
        f"/api/response-jobs/{job['id']}/cancel",
        headers={"Idempotency-Key": key or str(uuid4()), **({"If-Match": etag} if etag else {})},
    )
    assert cancel(first, None).status_code == 428
    stale = cancel(first, f'"response_job:{first["id"]}:7"')
    assert stale.status_code == 412 and stale.json()["detail"]["etag"] == first["etag"]
    audits = _counts(engine)[3]
    cancelled = cancel(first, first["etag"], key="cancel-01")
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["result"] == {"kind": "response_job", "id": first["id"], "record_revision": None, "context_revision": None, "control_revision": "1"}
    assert cancel(first, first["etag"], key="cancel-01").json() == cancelled.json()
    detail = client.get(f"/api/response-jobs/{first['id']}").json()
    assert detail["state"] == "cancelled" and detail["cancel_requested_at"] and detail["finished_at"]
    assert _counts(engine)[3] == audits + 1
    again = cancel(first, detail["etag"])
    assert again.status_code == 200 and again.json()["result"]["control_revision"] == "1"
    assert _counts(engine)[3] == audits + 1
    monkeypatch.setenv("FEATURE_RESPONSES_ENABLED", "false")
    disabled = _recompute(client, experiment_id, {"run_ids": [str(run_ids[0])], "spec_version_ids": [version_id]})
    assert disabled.status_code == 404 and disabled.json()["detail"]["code"] == "capability_unavailable"
    still = cancel(second, second["etag"])
    assert still.status_code == 200, still.text
    assert client.get(f"/api/response-jobs/{second['id']}").json()["state"] == "cancelled"
    assert client.get(f"/api/experiments/{experiment_id}/responses").status_code == 200
    with Session(engine) as db:
        with pytest.raises(IntegrityError, match="terminal"):
            db.execute(text("UPDATE response_jobs SET state = 'queued', control_revision = control_revision + 1, finished_at = NULL, cancel_requested_at = NULL"))
        db.rollback()
        with pytest.raises(IntegrityError, match="request identity is immutable"):
            db.execute(text("UPDATE response_jobs SET run_id = :run, control_revision = control_revision + 1 WHERE state = 'cancelled'"), {"run": uuid4()})
        db.rollback()


def test_matrix_reports_complete_scope_empty_units_and_explicit_reference_state(responses, monkeypatch):
    from sqlalchemy import event
    from app.services import scientific_methods

    client, engine, _, catalogue = responses
    experiment_id, run_ids, reference_id = _experiment_with_runs(client, engine, runs=3)
    bound = client.post(
        f"/api/experiments/{experiment_id}/runs",
        json={"bindings": [
            {"run_id": str(run_id), "unit": {"position": index + 1, "sample_role": role,
                                             "block_label": block}}
            for index, (run_id, role, block) in enumerate(zip(
                run_ids, ("treatment", "control", "blank"), ("A", "A", None), strict=True
            ))
        ]},
        headers={"Idempotency-Key": str(uuid4()), "If-Match": _etag(client, experiment_id)},
    )
    assert bound.status_code == 200, bound.text
    planned = client.put(
        f"/api/experiments/{experiment_id}/design-units",
        json={"units": [{"position": 4, "sample_role": "treatment"}]},
        headers={"Idempotency-Key": str(uuid4()), "If-Match": _etag(client, experiment_id)},
    )
    assert planned.status_code == 200, planned.text
    with Session(engine) as db:
        db.get(Run, reference_id).status = "archived"
        db.commit()
    added = client.post(f"/api/experiments/{experiment_id}/reference-runs",
                        json={"run_id": str(reference_id), "label": "Archived control", "position": 1},
                        headers={"Idempotency-Key": str(uuid4()), "If-Match": _etag(client, experiment_id)})
    assert added.status_code == 200, added.text
    created = _put_responses(client, experiment_id, {"responses": [
        {"label": f"Response {index}", "position": index + 1, "is_primary": index == 0,
         "spec": _spec(catalogue)} for index in range(5)
    ]})
    assert created.status_code == 200, created.text
    captured = []

    def no_science(*_args, **_kwargs):
        pytest.fail("A prepared matrix must never evaluate science")

    def statements(_connection, _cursor, statement, *_args):
        lowered = statement.lower()
        assert not any(f"from {table}" in lowered or f"join {table}" in lowered
                       for table in ("measurements", "assay_results", "measurements_raw",
                                     "measurements_normalized", "scientific_manifest_chunks"))
        captured.append(lowered)

    monkeypatch.setattr(scientific_methods, "evaluate", no_science)
    event.listen(engine, "before_cursor_execute", statements)
    try:
        from app.db import database
        event.listen(database.engine, "before_cursor_execute", statements)
        try:
            first = client.get(f"/api/experiments/{experiment_id}/matrix", params={"limit": 1})
            second = client.get(f"/api/experiments/{experiment_id}/matrix", params={"limit": 2, "offset": 1})
        finally:
            event.remove(database.engine, "before_cursor_execute", statements)
    finally:
        event.remove(engine, "before_cursor_execute", statements)
    assert first.status_code == second.status_code == 200, first.text
    assert first.headers["Cache-Control"] == "private, no-store"
    one, two = first.json(), second.json()
    assert one["totals"] == two["totals"]
    assert one["totals"]["runs"] == 3 and one["totals"]["unexecuted_units"] == 1
    assert sum(group["count"] for group in one["totals"]["groups"]) == 3
    assert one["totals"]["active_responses"] == 5 and len(one["responses"]) == 4
    assert len(one["rows"]) == 1 and len(two["rows"]) == 2
    assert one["resolved_run_ids"] == two["resolved_run_ids"] == sorted(map(str, run_ids))
    assert all(cell["freshness"] == "uncomputed" and cell["scalar"] is None
               for row in [*one["rows"], *two["rows"]] for cell in row["cells"])
    assert captured
    params = [("reference_run_ids", str(reference_id)), ("run_ids", str(reference_id)),
              ("run_ids", str(run_ids[1]))]
    selected = client.get(f"/api/experiments/{experiment_id}/matrix", params=params)
    assert selected.status_code == 200, selected.text
    selected = selected.json()
    assert selected["totals"]["runs"] == 2 and selected["totals"]["references"] == 1
    assert selected["resolved_run_ids"] == [str(reference_id), str(run_ids[1])]
    assert selected["rows"][0]["archived"] and selected["rows"][0]["unit"] is None
    assert selected["rows"][0]["reference_label"] == "Archived control"
    assert selected["rows"][1]["unit"]["sample_role"] == "control"
    from app.services import prepared_study
    monkeypatch.setattr(prepared_study, "PREPARED_BYTES", 100)
    oversized = client.get(f"/api/experiments/{experiment_id}/matrix")
    assert oversized.status_code == 413
    assert oversized.json()["detail"]["code"] == "prepared_payload_too_large"


def test_matrix_bounds_visibility_and_legacy_pages_never_claim_complete_sorting(responses):
    from fastapi import HTTPException
    from app.db.database import scientific_read_session
    from app.schemas.prepared_study import PreparedSelection
    from app.services.prepared_study import prepare_study

    client, engine, _, catalogue = responses
    experiment_id, run_ids, foreign_id = _experiment_with_runs(client, engine, runs=501)
    created = _put_responses(client, experiment_id, {"responses": [
        {"label": "Titer", "position": 1, "is_primary": True, "spec": _spec(catalogue)}
    ]})
    assert created.status_code == 200, created.text
    path = f"/api/experiments/{experiment_id}/matrix"
    page = client.get(path, params={"offset": 499, "limit": 200})
    assert page.status_code == 200, page.text
    payload = page.json()
    assert payload["over_capacity"] and not payload["cohort_complete"]
    assert payload["totals"]["runs"] == 501 and len(payload["rows"]) == 2
    assert payload["resolved_run_ids"] == [row["id"] for row in payload["rows"]]
    column = payload["responses"][0]["id"]
    refused = client.get(path, params={"sort_response_id": column})
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "prepared_cohort_over_capacity"
    import json
    for controls in (
        {"condition_kind": "planned"},
        {"sort": json.dumps({"kind": "run_name", "direction": "asc"})},
        {"condition_kind": "planned", "group_by": "treatment"},
        {"value_filter": json.dumps({"kind": "response", "response_id": column,
                                     "operator": "gt", "value": "99999"})},
    ):
        transformed = client.get(path, params=controls)
        assert transformed.status_code == 409, transformed.text
        assert transformed.json()["detail"]["code"] == "prepared_cohort_over_capacity"
    with scientific_read_session(engine) as db, pytest.raises(HTTPException) as failure:
        prepare_study(db, DEVELOPMENT_SANDBOX_ID, experiment_id, PreparedSelection())
    assert failure.value.detail["code"] == "prepared_cohort_over_capacity"
    for params in ({"limit": 201}, [("run_ids", str(run_ids[0]))] * 2,
                   [("response_ids", str(uuid4()))] * 13):
        assert client.get(path, params=params).status_code == 422
    for params in ({"run_ids": str(foreign_id)}, {"reference_run_ids": str(foreign_id)},
                   {"response_ids": str(uuid4())}):
        hidden = client.get(path, params=params)
        assert hidden.status_code == 404 and hidden.json()["detail"] == {"code": "not_found"}
        assert hidden.headers["Cache-Control"] == "private, no-store"


def test_matrix_snapshot_keeps_context_and_run_revisions_coherent_during_a_concurrent_edit(
    responses, monkeypatch,
):
    from app.models.domain import Experiment
    from app.services import prepared_study

    client, engine, _, _ = responses
    experiment_id, run_ids, _ = _experiment_with_runs(client, engine, runs=1)
    path = f"/api/experiments/{experiment_id}/matrix"
    before = client.get(path).json()
    original = prepared_study._cohort

    def concurrent_change(db, workspace_id, identity, selection):
        with Session(engine) as writer:
            writer.get(Run, run_ids[0]).data_revision += 1
            study = writer.get(Experiment, experiment_id)
            study.name = "Concurrent name"
            study.record_revision += 1
            study.context_revision += 1
            writer.commit()
        monkeypatch.setattr(prepared_study, "_cohort", original)
        return original(db, workspace_id, identity, selection)

    monkeypatch.setattr(prepared_study, "_cohort", concurrent_change)
    concurrent = client.get(path)
    assert concurrent.status_code == 200, concurrent.text
    assert concurrent.json() == before
    after = client.get(path).json()
    assert int(after["rows"][0]["data_revision"]) == int(before["rows"][0]["data_revision"]) + 1
    assert int(after["record_revision"]) == int(before["record_revision"]) + 1
    assert int(after["context_revision"]) == int(before["context_revision"]) + 1


def test_response_discovery_scopes_current_members_references_and_selected_ids(responses):
    from app.models.domain import Acquisition

    client, engine, _, _ = responses
    experiment_id, run_ids, reference_id = _experiment_with_runs(client, engine, runs=3)
    with Session(engine) as db:
        acquisitions = [Acquisition(id=uuid4(), workspace_id=DEVELOPMENT_SANDBOX_ID, run_id=run_id,
                                    source_kind=kind, identity_status="recorded",
                                    native_origin={"schema_version": 1, "kind": "absolute_utc"})
                        for run_id, kind in [(run_ids[0], "timeseries"), (run_ids[1], "timeseries"),
                                             (reference_id, "timeseries"), (run_ids[0], "assay")]]
        db.add_all(acquisitions)
        db.commit()
        acquisition_ids = [row.id for row in acquisitions]
    base = f"/api/experiments/{experiment_id}/response-input-runs"
    first = client.get(base, params={"limit": 1})
    assert first.status_code == 200, first.text
    assert first.headers["Cache-Control"] == "private, no-store"
    assert first.json()["total"] == 3 and len(first.json()["runs"]) == 1
    selected = client.get(base, params=[("ids", str(run_ids[2])), ("ids", str(run_ids[0]))])
    assert selected.status_code == 200, selected.text
    assert selected.json()["total"] == 3
    assert selected.json()["selection_mode"] == "explicit" and selected.json()["limit"] == 2
    assert [row["id"] for row in selected.json()["runs"]] == list(map(str, (run_ids[2], run_ids[0])))
    added = client.post(f"/api/experiments/{experiment_id}/reference-runs",
                        json={"run_id": str(reference_id), "label": "Reference probe", "position": 1},
                        headers={"Idempotency-Key": str(uuid4()), "If-Match": _etag(client, experiment_id)})
    assert added.status_code == 200, added.text
    assert client.get(base).json()["total"] == 3
    combined = client.get(base, params={"include_references": True}).json()
    assert combined["total"] == 4
    reference = next(row for row in combined["runs"] if row["id"] == str(reference_id))
    assert reference["membership"] == "reference" and reference["reference_label"] == "Reference probe"
    assert reference["reference_id"] is not None
    reference_path = f"{base}/{reference_id}/acquisitions"
    assert client.get(reference_path).status_code == 404
    explicit_reference = client.get(reference_path, params={"as_reference": True})
    assert explicit_reference.status_code == 200, explicit_reference.text
    assert explicit_reference.json()["context"]["run"] == reference
    acquisition_path = f"{base}/{run_ids[0]}/acquisitions"
    assert client.get(acquisition_path).json()["total"] == 2
    assert client.get(acquisition_path, params={"source_kind": "timeseries"}).json()["total"] == 1
    for params in ({"ids": str(acquisition_ids[1])}, {"as_reference": True},
                   {"ids": str(acquisition_ids[3]), "source_kind": "timeseries"}):
        hidden = client.get(acquisition_path, params=params)
        assert hidden.status_code == 404 and hidden.json()["detail"] == {"code": "not_found"}
        assert hidden.headers["Cache-Control"] == "private, no-store"
    with Session(engine) as db:
        db.get(Run, reference_id).status = "archived"
        db.commit()
    assert client.get(base, params={"include_references": True}).json()["total"] == 3
    assert client.get(base, params={"include_references": True, "include_archived": True}).json()["total"] == 4
    assert client.get(reference_path, params={"as_reference": True}).json()["context"]["run"]["status"] == "archived"
    removed = client.post(f"/api/experiments/{experiment_id}/reference-runs/{reference_id}/remove",
                          headers={"Idempotency-Key": str(uuid4()), "If-Match": _etag(client, experiment_id)})
    assert removed.status_code == 200, removed.text
    assert client.get(reference_path, params={"as_reference": True}).status_code == 404


def test_run_acquisitions_list_one_runs_streams_without_a_study(responses):
    from app.models.domain import Acquisition

    client, engine, _, _ = responses
    _, run_ids, outside_run_id = _experiment_with_runs(client, engine, runs=1)
    with Session(engine) as db:
        acquisitions = [Acquisition(id=uuid4(), workspace_id=DEVELOPMENT_SANDBOX_ID, run_id=run_id,
                                    source_kind=kind, identity_status="recorded",
                                    native_origin={"schema_version": 1, "kind": "absolute_utc"},
                                    instrument_label=label)
                        for run_id, kind, label in [(outside_run_id, "timeseries", "Probe A"),
                                                    (outside_run_id, "assay", None),
                                                    (run_ids[0], "timeseries", "Probe B")]]
        db.add_all(acquisitions)
        db.commit()
        probe_a, assay, probe_b = (row.id for row in acquisitions)
    path = f"/api/runs/{outside_run_id}/acquisitions"
    listed = client.get(path)
    assert listed.status_code == 200, listed.text
    assert listed.headers["Cache-Control"] == "private, no-store"
    assert listed.json()["run_id"] == str(outside_run_id) and listed.json()["total"] == 2
    timeseries = client.get(path, params={"source_kind": "timeseries"}).json()
    assert [(row["id"], row["instrument_label"]) for row in timeseries["acquisitions"]] == [
        (str(probe_a), "Probe A")
    ]
    selected = client.get(path, params=[("ids", str(assay)), ("ids", str(probe_a))]).json()
    assert [row["id"] for row in selected["acquisitions"]] == [str(assay), str(probe_a)]
    for hidden in (client.get(path, params={"ids": str(probe_b)}),
                   client.get(f"/api/runs/{uuid4()}/acquisitions")):
        assert hidden.status_code == 404 and hidden.json()["detail"] == {"code": "not_found"}
        assert hidden.headers["Cache-Control"] == "private, no-store"


def test_response_discovery_metadata_pages_omit_large_blobs_and_refuse_bytes_before_hydration(
    responses, monkeypatch,
):
    from sqlalchemy import event
    from app.api.endpoints import runs
    from app.db import database
    from app.models.domain import Acquisition, ProcessPhase, RunEvent
    from app.services import scientific_methods

    client, engine, _, _ = responses
    experiment_id, run_ids, _ = _experiment_with_runs(client, engine, runs=1)
    run_id = run_ids[0]
    with Session(engine) as db:
        acquisitions = [Acquisition(
            id=uuid4(), workspace_id=DEVELOPMENT_SANDBOX_ID, run_id=run_id,
            source_kind="timeseries", identity_status="recorded",
            native_origin={"schema_version": 1, "kind": "absolute_utc",
                           "unused": "x" * 300000 if index == 0 else "small"},
            instrument_label="🧪" * 255, channel_label="🧪" * 255,
            technical_replicate_label="🧪" * 255,
        ) for index in range(100)]
        events = [RunEvent(id=uuid4(), run_id=run_id, event_type="feed", event_ts_utc=None,
                           time_source="manual", description="x" * 300000 if index == 0 else None)
                  for index in range(53)]
        phases = [ProcessPhase(id=uuid4(), run_id=run_id, phase_type="feed",
                               start_time_hours=float(index),
                               description="x" * 300000 if index == 0 else None)
                  for index in range(53)]
        db.add_all([*acquisitions, *events, *phases])
        db.commit()
        acquisition_ids = sorted(row.id for row in acquisitions)
        event_ids = sorted(row.id for row in events)
        phase_ids = sorted(row.id for row in phases)
    queries = []

    def no_science(*_args, **_kwargs):
        pytest.fail("Discovery must not compute science or run durations")

    def record(_conn, _cursor, statement, *_args):
        lowered = statement.lower()
        assert not any(f"from {table}" in lowered or f"join {table}" in lowered
                       for table in ("measurements", "measurements_raw", "measurements_normalized",
                                     "assay_results", "analysis_results", "scientific_input_manifests"))
        queries.append(lowered)

    monkeypatch.setattr(scientific_methods, "evaluate", no_science)
    monkeypatch.setattr(runs, "_measured_durations", no_science)
    base = f"/api/experiments/{experiment_id}/response-input-runs/{run_id}"
    event.listen(database.engine, "before_cursor_execute", record)
    try:
        for family, key, expected_ids in (("events", "events", event_ids), ("phases", "phases", phase_ids)):
            first = client.get(f"{base}/{family}")
            assert first.status_code == 200, first.text
            assert first.json()["total"] == 53 and len(first.json()[key]) == 50
            second = client.get(f"{base}/{family}", params={"offset": 50}).json()
            assert len(second[key]) == 3 and second["total"] == 53
            selected = client.get(f"{base}/{family}", params=[("ids", str(expected_ids[-1])),
                                                             ("ids", str(expected_ids[0]))]).json()
            assert [row["id"] for row in selected[key]] == list(map(str, (expected_ids[-1], expected_ids[0])))
            assert all("description" not in row and "metadata" not in row for row in first.json()[key])
        acquisitions = client.get(f"{base}/acquisitions")
        assert acquisitions.status_code == 200, acquisitions.text
        assert acquisitions.json()["total"] == 100 and len(acquisitions.json()["acquisitions"]) == 50
        assert acquisitions.json()["acquisitions"][0]["native_origin"] == {"schema_version": 1, "kind": "absolute_utc"}
        assert "eligible" not in acquisitions.json()["acquisitions"][0]
        queries.clear()
        excessive = client.get(f"{base}/acquisitions", params={"limit": 200})
        assert excessive.status_code == 413, excessive.text
        assert excessive.json()["detail"]["code"] == "response_input_metadata_too_large"
        assert not any(query.startswith("select acquisitions.id,") for query in queries)
        resolved = client.get(f"{base}/acquisitions", params={"ids": str(acquisition_ids[-1])})
        assert resolved.status_code == 200, resolved.text
        assert resolved.json()["acquisitions"][0]["id"] == str(acquisition_ids[-1])
        for params in ({"limit": 201}, {"offset": 1, "ids": str(acquisition_ids[0])},
                       [("ids", str(acquisition_ids[0]))] * 2):
            invalid = client.get(f"{base}/acquisitions", params=params)
            assert invalid.status_code == 422
            assert invalid.headers["Cache-Control"] == "private, no-store"
    finally:
        event.remove(database.engine, "before_cursor_execute", record)


def test_selected_metric_uuid_discovery_keeps_inactive_unreviewed_labels_and_old_code_route(responses):
    client, engine, _, catalogue = responses
    with Session(engine) as db:
        current = db.get(MeasurementType, catalogue["metric_id"])
        current.is_active = False
        current.is_reviewed = False
        selected = MeasurementType(id=uuid4(), code="selected", name="Selected is still a valid code",
                                   data_type="numeric", is_active=True, is_reviewed=True)
        db.add(selected)
        db.commit()
        selected_id = selected.id
    response = client.get("/api/metric-types/selected", params=[("ids", str(selected_id)),
                                                              ("ids", str(catalogue["metric_id"]))])
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "private, no-store"
    payload = response.json()
    assert [row["id"] for row in payload["metrics"]] == list(map(str, (selected_id, catalogue["metric_id"])))
    assert not payload["metrics"][1]["is_active"] and not payload["metrics"][1]["is_reviewed"]
    assert isinstance(payload["catalogue_epoch"], str)
    assert client.get("/api/metrics/selected").json()["id"] == str(selected_id)
    assert client.get("/api/metric-types/selected", params={"ids": str(uuid4())}).status_code == 404
    for params in ([("ids", str(selected_id))] * 2, [("ids", str(selected_id))] * 13):
        assert client.get("/api/metric-types/selected", params=params).status_code == 422


def test_summary_reports_uncomputed_denominators_and_requires_explicit_visible_factor_source(responses):
    client, engine, _, catalogue = responses
    experiment_id, run_ids, _ = _experiment_with_runs(client, engine, runs=2)
    bound = client.post(
        f"/api/experiments/{experiment_id}/runs",
        json={"bindings": [{"run_id": str(run_ids[0]),
                            "unit": {"position": 1, "sample_role": "control", "block_label": "A"}}]},
        headers={"Idempotency-Key": str(uuid4()), "If-Match": _etag(client, experiment_id)},
    )
    assert bound.status_code == 200, bound.text
    defined = _put_responses(client, experiment_id, {"responses": [{
        "label": "Titer", "position": 1, "is_primary": True, "spec": _spec(catalogue),
    }]})
    assert defined.status_code == 200, defined.text
    response = client.get(f"/api/experiments/{experiment_id}/summary", params={"limit": 1})
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "private, no-store"
    summary = response.json()["responses"][0]
    assert summary["candidate_count"] == 2 and summary["eligible_count"] == 0
    assert summary["exclusions"] == {"uncomputed": 1, "unplanned": 1}
    assert summary["members"] == []
    assert {block["block_label"] for block in summary["blocks"]} == {"A", None}
    missing_source = client.get(f"/api/experiments/{experiment_id}/summary", params={"factor_id": str(uuid4())})
    assert missing_source.status_code == 422
    hidden = client.get(f"/api/experiments/{experiment_id}/summary", params={
        "factor_id": str(uuid4()), "condition_kind": "recorded",
    })
    assert hidden.status_code == 404 and hidden.json()["detail"] == {"code": "not_found"}


def test_prepared_completion_freezes_all_columns_and_home_reference_coverage(responses, monkeypatch):
    from app.models.domain import ExperimentCompletionSnapshot, ExperimentCompletionScalarPin
    from app.services import completion_responses

    client, engine, _, catalogue = responses
    experiment_id, run_ids, reference_id = _experiment_with_runs(client, engine, runs=3)
    assert _transition(client, experiment_id, {"action": "start"}).status_code == 200
    body = {"action": "complete", "conclusion": "Reviewed all executions."}
    empty = _transition(client, experiment_id, body)
    assert empty.status_code == 409 and empty.json()["detail"]["reasons"] == ["no_response_definitions"]
    defined = _put_responses(client, experiment_id, {"responses": [
        {"label": f"Response {index}", "position": index + 1, "is_primary": index == 0,
         "spec": _spec(catalogue)} for index in range(5)
    ]})
    assert defined.status_code == 200, defined.text
    added = client.post(f"/api/experiments/{experiment_id}/reference-runs",
                        json={"run_id": str(reference_id), "label": "Prior batch", "position": 1},
                        headers={"Idempotency-Key": str(uuid4()), "If-Match": _etag(client, experiment_id)})
    assert added.status_code == 200, added.text
    with Session(engine) as db:
        db.get(Run, run_ids[-1]).status = "archived"
        db.commit()
    incomplete = _transition(client, experiment_id, body)
    assert incomplete.status_code == 409 and incomplete.json()["detail"]["reasons"] == ["uncomputed_response"]
    for request in ({**body, "acknowledge_incomplete": True}, {**body, "reason": "Pending"}):
        assert _transition(client, experiment_id, request).status_code == 409
    original = completion_responses.prepare_study
    locked = []

    def check_concurrent_locks(db, *args, **kwargs):
        with engine.connect() as other:
            for statement, values in (
                ("SELECT id FROM experiments WHERE id=:id FOR UPDATE NOWAIT", {"id": experiment_id}),
                ("SELECT id FROM runs WHERE id=:id FOR UPDATE NOWAIT", {"id": reference_id}),
                ("SELECT id FROM experiment_response_definitions WHERE experiment_id=:id FOR UPDATE NOWAIT", {"id": experiment_id}),
                ("SELECT id FROM active_pilot_catalogue_plan WHERE id=1 FOR UPDATE NOWAIT", {}),
            ):
                with pytest.raises(DBAPIError) as caught:
                    other.execute(text(statement), values)
                assert caught.value.orig.sqlstate == "55P03"
                other.rollback()
                locked.append(statement)
        return original(db, *args, **kwargs)

    monkeypatch.setattr(completion_responses, "prepare_study", check_concurrent_locks)
    completed = _transition(client, experiment_id, {**body, "acknowledge_incomplete": True,
                                                   "reason": "Documented missing preparation."})
    assert completed.status_code == 200, completed.text
    assert len(locked) == 4
    listed = client.get(f"/api/experiments/{experiment_id}/completion-snapshots").json()
    assert listed["total"] == 1 and "response_manifest" not in listed["snapshots"][0]
    snapshot_id = listed["snapshots"][0]["id"]
    detail = client.get(f"/api/experiments/{experiment_id}/completion-snapshots/{snapshot_id}").json()
    manifest = detail["response_manifest"]
    assert manifest["incomplete_reasons"] == ["uncomputed_response"]
    assert len(manifest["matrix"]["responses"]) == 5
    assert len(manifest["matrix"]["rows"]) == 4
    assert {row["id"] for row in manifest["matrix"]["rows"]} == set(map(str, [*run_ids, reference_id]))
    assert detail["scalar_pins"]["total"] == 0
    with Session(engine) as db:
        assert db.query(ExperimentCompletionSnapshot).count() == 1
        assert db.query(ExperimentCompletionScalarPin).count() == 0
        assert db.query(ResponseJob).count() == 0


@pytest.mark.integration
def test_a_storage_refusal_names_its_cause_and_figures_on_the_job(responses):
    """`storage_refused` alone told an operator nothing about what to free or raise."""

    client, engine, actor, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=1)
    with Session(engine) as db:
        claimed = _claim(db)
        finalize_attempt(
            db,
            job_id=claimed.job_id,
            attempt_id=claimed.attempt_id,
            token=claimed.token,
            code="storage_refused",
            detail={
                "refusal": "retained_capacity_exhausted",
                "requested_bytes": 2147483648,
                "available_bytes": 16384,
            },
            exit_confirmed=True,
            backend_confirmed=True,
            actor_name="tester",
        )
        db.commit()
    read = client.get(f"/api/response-jobs/{claimed.job_id}")
    assert read.status_code == 200, read.text
    body = read.json()
    assert body["state"] == "failed" and body["failure_code"] == "storage_refused"
    assert body["failure_detail"] == {
        "refusal": "retained_capacity_exhausted",
        "requested_bytes": 2147483648,
        "available_bytes": 16384,
    }


@pytest.mark.integration
def test_an_exhausted_scientific_reservation_reports_both_byte_figures(responses, tmp_path):
    from app.models.domain import RetainedStorageCapacity, ScientificStorageBudget
    from app.services.retained_storage import RetainedStorageError, reserve_scientific_storage

    client, engine, actor, catalogue = responses
    _experiment_with_runs(client, engine, runs=1)
    with Session(engine) as db:
        digest = "0" * 64
        db.add(
            RetainedStorageCapacity(
                id=1,
                volume_device=tmp_path.stat().st_dev,
                minimum_free_bytes=0,
                reserved_bytes=0,
                measurement_digest=digest,
            )
        )
        db.add(
            ScientificStorageBudget(
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                retained_limit_bytes=1024,
                accounted_bytes=0,
                reserved_bytes=0,
                measurement_digest=digest,
            )
        )
        db.commit()
    with pytest.raises(RetainedStorageError) as refused:
        reserve_scientific_storage(
            engine,
            actor,
            request_id=uuid4(),
            attempt_id=uuid4(),
            max_bytes=64 * 1024**2,
            storage_root=tmp_path,
        )
    assert refused.value.code == "retained_capacity_exhausted"
    assert refused.value.detail == {"requested_bytes": 64 * 1024**2, "available_bytes": 1024}


def test_matrix_table_controls_apply_before_paging_and_match_export_and_scientific_query(responses):
    import json

    client, engine, _, _ = responses
    experiment_id, run_ids, _ = _experiment_with_runs(client, engine, runs=60)
    root = f"/api/experiments/{experiment_id}"
    bound = client.post(root + "/runs", json={"bindings": [
        {"run_id": str(run_id), "unit": {"position": index + 1, "sample_role": "treatment"}}
        for index, run_id in enumerate(run_ids)
    ]}, headers={"Idempotency-Key": str(uuid4()), "If-Match": _etag(client, experiment_id)})
    assert bound.status_code == 200, bound.text
    factor = client.put(root + "/factors", json={"factors": [
        {"name": "Dose", "kind": "numeric", "position": 1, "dimensionless": True}
    ]}, headers={"Idempotency-Key": str(uuid4()), "If-Match": _etag(client, experiment_id)})
    assert factor.status_code == 200, factor.text
    factor = client.get(root + "/factors").json()["factors"][0]
    units = client.get(root + "/design-units", params={"limit": 200}).json()["units"]
    assigned = client.put(root + "/conditions", json={"assignments": [
        {"unit_id": unit["id"], "factor_id": factor["id"], "kind": "planned",
         "value_numeric": str((unit["position"] - 1) % 3)} for unit in units
    ]}, headers={"Idempotency-Key": str(uuid4()), "If-Match": _etag(client, experiment_id)})
    assert assigned.status_code == 200, assigned.text
    version = factor["active_version"]["id"]
    controls = {"condition_kind": "planned", "factor_version_ids": [version], "group_by": "treatment",
                "sort": {"kind": "factor", "factor_version_id": version, "direction": "asc"},
                "value_filter": {"kind": "factor", "factor_version_id": version,
                                 "operator": "gte", "value": "1"}, "limit": 5, "offset": 18}
    params = {key: json.dumps(value) if isinstance(value, (dict, list)) else value
              for key, value in controls.items()}
    response = client.get(root + "/matrix", params=params)
    assert response.status_code == 200, response.text
    matrix = response.json()
    assert matrix["totals"]["runs"] == 60 and matrix["filtered_runs"] == 40
    assert len(matrix["resolved_run_ids"]) == 40 and len(matrix["rows"]) == 5
    assert [group["visible_runs"] for group in matrix["treatment_groups"]] == [2, 3]
    assert matrix["treatment_groups"][0]["continued_before"]
    assert matrix["treatment_groups"][1]["continued_after"]
    exported = client.get(root + "/export", params={**params, "representation": "matrix"})
    assert exported.status_code == 200, exported.text
    assert exported.json()["matrix"] == matrix
    scientific = client.post("/api/scientific-queries", json={
        "kind": "table", "experiment_id": str(experiment_id), **controls,
    })
    assert scientific.status_code == 200, scientific.text
    assert scientific.json()["matrix"] == matrix
    estimate = client.post("/api/scientific-queries/estimate", json={
        "kind": "table", "experiment_id": str(experiment_id), **controls,
    })
    assert estimate.status_code == 200, estimate.text
    assert estimate.json()["prepared"]["home_runs"] == 60
    hidden = client.get(root + "/matrix", params={"condition_kind": "planned", "factor_version_ids": "[]"})
    assert hidden.status_code == 200 and hidden.json()["factor_columns"] == []
    for changed in ({"sort": "[]"}, {"factor_version_ids": json.dumps([str(uuid4())])}):
        refused = client.get(root + "/matrix", params={**params, **changed})
        assert refused.status_code == (422 if "sort" in changed else 404), refused.text
        assert refused.headers["Cache-Control"] == "private, no-store"
