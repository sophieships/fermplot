"""Prepared-study refusals keep their status and detail at every caller that reaches them."""

import json
from uuid import uuid4

import pytest

from app.services import prepared_study
from tests.artifact_fixtures import (
    _async_refresh,
    _created_artifact,
    _table_spec,
    claim_materialization,
    materialize,
)
from tests.artifact_fixtures import (
    artifact_study as artifact_study,
)
from tests.artifact_fixtures import (
    series_study as series_study,
)
from tests.planning_fixtures import _transition
from tests.response_fixtures import (
    _etag,
    _experiment_with_runs,
    _put_responses,
    _spec,
)
from tests.response_fixtures import (
    responses as responses,
)

pytestmark = pytest.mark.integration

PRIVATE = "private, no-store"


def _headers(client, experiment_id):
    return {"Idempotency-Key": str(uuid4()), "If-Match": _etag(client, experiment_id)}


def _get_params(controls):
    params = []
    for key, value in controls.items():
        if key == "response_ids":
            params += [(key, item) for item in value]
        else:
            params.append((key, json.dumps(value) if isinstance(value, (dict, list)) else value))
    return params


def _with_titer(client, engine, catalogue, *, runs):
    experiment_id, run_ids, _ = _experiment_with_runs(client, engine, runs=runs)
    titer = {"label": "Titer", "position": 1, "is_primary": True, "spec": _spec(catalogue)}
    created = _put_responses(client, experiment_id, {"responses": [titer]})
    assert created.status_code == 200, created.text
    return experiment_id, run_ids


def _designed_study(client, engine, catalogue):
    experiment_id, run_ids = _with_titer(client, engine, catalogue, runs=2)
    root = f"/api/experiments/{experiment_id}"
    bindings = [
        {
            "run_id": str(run_ids[position - 1]),
            "unit": {"position": position, "sample_role": "treatment"},
        }
        for position in (1, 2)
    ]
    bound = client.post(
        root + "/runs", json={"bindings": bindings}, headers=_headers(client, experiment_id)
    )
    assert bound.status_code == 200, bound.text
    factors = client.put(
        root + "/factors",
        json={
            "factors": [
                {"name": "Dose", "kind": "numeric", "position": 1, "dimensionless": True},
                {"name": "Feed", "kind": "categorical", "levels": ["A", "B"], "position": 2},
            ]
        },
        headers=_headers(client, experiment_id),
    )
    assert factors.status_code == 200, factors.text
    listed = {row["name"]: row for row in client.get(root + "/factors").json()["factors"]}
    units = client.get(root + "/design-units").json()["units"]
    assigned = client.put(
        root + "/conditions",
        json={
            "assignments": [
                assignment
                for unit in units
                for assignment in (
                    {
                        "unit_id": unit["id"],
                        "factor_id": listed["Dose"]["id"],
                        "kind": "planned",
                        "value_numeric": "1",
                    },
                    {
                        "unit_id": unit["id"],
                        "factor_id": listed["Feed"]["id"],
                        "kind": "planned",
                        "value_categorical": "A",
                    },
                )
            ]
        },
        headers=_headers(client, experiment_id),
    )
    assert assigned.status_code == 200, assigned.text
    return (
        experiment_id,
        listed["Dose"]["active_version"]["id"],
        listed["Feed"]["active_version"]["id"],
    )


def test_matrix_selection_refusals_match_across_matrix_export_and_scientific_query(responses):
    client, engine, _, catalogue = responses
    experiment_id, dose, feed = _designed_study(client, engine, catalogue)
    root = f"/api/experiments/{experiment_id}"
    missing = str(uuid4())
    cases = [
        (
            {
                "condition_kind": "planned",
                "factor_version_ids": [dose],
                "sort": {"kind": "factor", "factor_version_id": feed, "direction": "asc"},
            },
            422,
            {"code": "matrix_sort_factor_not_selected"},
        ),
        (
            {
                "condition_kind": "planned",
                "factor_version_ids": [dose],
                "value_filter": {
                    "kind": "factor",
                    "factor_version_id": feed,
                    "operator": "gte",
                    "value": "1",
                },
            },
            422,
            {"code": "matrix_filter_factor_not_selected"},
        ),
        (
            {
                "condition_kind": "planned",
                "value_filter": {
                    "kind": "factor",
                    "factor_version_id": feed,
                    "operator": "gte",
                    "value": "1",
                },
            },
            422,
            {"code": "matrix_filter_factor_not_numeric"},
        ),
        (
            {"sort": {"kind": "response", "response_id": missing, "direction": "asc"}},
            422,
            {"code": "matrix_sort_response_not_selected"},
        ),
        (
            {
                "value_filter": {
                    "kind": "response",
                    "response_id": missing,
                    "operator": "gt",
                    "value": "0",
                }
            },
            422,
            {"code": "matrix_filter_response_not_selected"},
        ),
        ({"sort_response_id": missing}, 422, {"code": "matrix_sort_response_not_selected"}),
        (
            {"condition_kind": "planned", "factor_version_ids": [missing]},
            404,
            {"code": "not_found"},
        ),
        ({"response_ids": [missing]}, 404, {"code": "not_found"}),
    ]
    for controls, status, detail in cases:
        params = _get_params(controls)
        answers = {
            "matrix": client.get(root + "/matrix", params=params),
            "export": client.get(root + "/export", params=[*params, ("representation", "matrix")]),
            "scientific query": client.post(
                "/api/scientific-queries",
                json={
                    "kind": "table",
                    "experiment_id": str(experiment_id),
                    **controls,
                },
            ),
            "scientific estimate": client.post(
                "/api/scientific-queries/estimate",
                json={
                    "kind": "table",
                    "experiment_id": str(experiment_id),
                    **controls,
                },
            ),
        }
        for caller, answer in answers.items():
            assert (caller, answer.status_code, answer.json()["detail"]) == (
                caller,
                status,
                detail,
            ), controls
            assert answer.headers["Cache-Control"] == PRIVATE, (caller, controls)


def test_summary_refuses_an_unknown_response_and_an_oversized_study(responses, monkeypatch):
    client, engine, _, catalogue = responses
    experiment_id, _, _ = _designed_study(client, engine, catalogue)
    path = f"/api/experiments/{experiment_id}/summary"
    hidden = client.get(path, params={"response_ids": str(uuid4())})
    assert (hidden.status_code, hidden.json()["detail"]) == (404, {"code": "not_found"})
    assert hidden.headers["Cache-Control"] == PRIVATE
    monkeypatch.setattr(prepared_study, "PREPARED_BYTES", 100)
    for answer in (
        client.get(path),
        client.get(f"/api/experiments/{experiment_id}/matrix"),
        client.get(f"/api/experiments/{experiment_id}/export", params={"representation": "matrix"}),
    ):
        assert answer.status_code == 413
        assert answer.json()["detail"] == {"code": "prepared_payload_too_large"}
        assert answer.headers["Cache-Control"] == PRIVATE


def test_an_over_capacity_cohort_refuses_reordering_and_completion(responses):
    client, engine, _, catalogue = responses
    experiment_id, _ = _with_titer(client, engine, catalogue, runs=501)
    response_id = client.get(f"/api/experiments/{experiment_id}/responses").json()["responses"][0][
        "id"
    ]
    sorted_page = client.get(
        f"/api/experiments/{experiment_id}/matrix", params={"sort_response_id": response_id}
    )
    assert sorted_page.status_code == 409
    assert sorted_page.json()["detail"] == {"code": "prepared_cohort_over_capacity"}
    assert _transition(client, experiment_id, {"action": "start"}).status_code == 200
    completed = _transition(
        client,
        experiment_id,
        {
            "action": "complete",
            "conclusion": "Reviewed.",
            "acknowledge_incomplete": True,
            "reason": "Pending",
        },
    )
    assert completed.status_code == 409
    assert completed.json()["detail"] == {"code": "prepared_cohort_over_capacity"}
    assert completed.headers["Cache-Control"] == PRIVATE


def test_a_table_artifact_whose_response_retired_is_refused_inline_and_by_its_worker(
    artifact_study,
):
    client, experiment_id = artifact_study.client, artifact_study.experiment_id
    added = _put_responses(
        client,
        experiment_id,
        {
            "responses": [
                {"label": "Second", "position": 2, "spec": _spec(artifact_study.catalogue)}
            ]
        },
    )
    assert added.status_code == 200, added.text
    second = next(
        row["id"]
        for row in client.get(f"/api/experiments/{experiment_id}/responses").json()["responses"]
        if row["label"] == "Second"
    )
    spec = _table_spec(artifact_study)
    spec["query"]["response_ids"] = [second]
    artifact_id = _created_artifact(artifact_study, spec)
    accepted = _async_refresh(artifact_study, artifact_id)
    assert accepted.status_code == 202, accepted.text
    retired = _put_responses(client, experiment_id, {"responses": [{"id": second, "retire": True}]})
    assert retired.status_code == 200, retired.text

    inline = client.post(
        f"/api/artifacts/{artifact_id}/refresh",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": artifact_study.etag(artifact_id)},
        json={},
    )
    assert (inline.status_code, inline.json()["detail"]) == (404, {"code": "not_found"})
    assert inline.headers["Cache-Control"] == PRIVATE

    claim = claim_materialization(artifact_study.engine)
    assert claim is not None
    assert materialize(claim, artifact_study.engine) == "not_found"


def test_a_reference_or_run_outside_the_study_cohort_is_hidden(responses):
    client, engine, _, _ = responses
    experiment_id, _, foreign_id = _experiment_with_runs(client, engine, runs=1)
    root = f"/api/experiments/{experiment_id}"
    for params in ({"run_ids": str(foreign_id)}, {"reference_run_ids": str(foreign_id)}):
        for answer in (
            client.get(root + "/matrix", params=params),
            client.get(root + "/summary", params=params),
            client.get(root + "/export", params={**params, "representation": "matrix"}),
        ):
            assert (answer.status_code, answer.json()["detail"]) == (404, {"code": "not_found"})
            assert answer.headers["Cache-Control"] == PRIVATE
    scientific = client.post(
        "/api/scientific-queries",
        json={
            "kind": "table",
            "experiment_id": str(experiment_id),
            "reference_run_ids": [str(foreign_id)],
        },
    )
    assert (scientific.status_code, scientific.json()["detail"]) == (404, {"code": "not_found"})
