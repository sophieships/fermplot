"""Event windows resolve catalog identities and replay stored label selectors."""

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.db.corpus.studies import StudyResponse
from app.models.domain import MeasurementType, Run, RunEvent
from app.schemas.scientific_specs import ScientificSpecV1
from tests.response_fixtures import (
    _activate_plan,
    _experiment_with_runs,
    _put_responses,
    _recompute,
    _versions,
    claim_response,
    publish_claimed_response,
)
from tests.response_fixtures import responses as responses
from tests.retained_execution_fixtures import attach_retained_source, prepare, publish, retained_run
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.retained_replay import replay_retained_scalar

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("scalar_fixture", [10.0], indirect=True)
@pytest.mark.parametrize(
    ("stored_types", "expected_kind", "expected_reason"),
    [
        (["Inoculation"], "event", None),
        ([" INOCULATION "], "event", None),
        (["\tInoculation\t"], "event", None),
        (["inoculation\n"], "event", None),
        (["Inoculation", "inoculation"], "unresolved", "event_repeated"),
        (["induction"], "unresolved", "event_missing"),
    ],
)
def test_an_event_window_matches_the_event_type_trimmed_and_lower_cased(
    scalar_fixture, stored_types, expected_kind, expected_reason
):
    fixture = scalar_fixture
    with Session(fixture.engine) as db:
        origin = db.get(Run, fixture.run_id).origin_ts_utc
        event_ids = [uuid4() for _ in stored_types]
        db.add_all(
            RunEvent(
                id=event_id,
                run_id=fixture.run_id,
                event_type=event_type,
                event_ts_utc=origin + timedelta(hours=11),
            )
            for event_id, event_type in zip(event_ids, stored_types, strict=True)
        )
        db.commit()
    payload = fixture.spec.model_dump(mode="json")
    payload["selection"]["window"] = {
        "kind": "event",
        "event": {"policy": "unique_event_type:v1", "event_type": "inoculation"},
    }
    payload["calculation"] = {"method": "event_value:v1", "parameters": {"selection": "exact"}}
    fixture.spec = ScientificSpecV1.model_validate(payload)

    prepared, guard = prepare(fixture)

    recorded = prepared.context.window
    assert (recorded.kind, recorded.reason) == (expected_kind, expected_reason)
    if expected_kind == "event":
        assert (recorded.instance_id, recorded.event_hours) == (event_ids[0], 11.0)
        assert prepared.context.result.value == 3
    if stored_types == [" INOCULATION "]:
        published = publish(fixture, prepared, guard)
        replayed = replay_retained_scalar(
            fixture.engine,
            fixture.actor,
            published.execution_id,
            storage_root=fixture.root,
            checkpoint=guard.check_active,
        )
        assert replayed.value == 3


@pytest.fixture
def event_window_study(responses, guarded_database, tmp_path):
    client, engine, _, catalogue = responses
    experiment_id, _, _ = _experiment_with_runs(client, engine, runs=0)
    _activate_plan(engine, catalogue, source_unit_ids=[catalogue["unit_id"]])

    def add_run(label, events, *, quota=True):
        with Session(engine) as db:
            metric = db.get_one(MeasurementType, catalogue["metric_id"])
            run = retained_run(
                db, metric, name=label, experiment_id=experiment_id, hours_offset=10.0
            )
            attach_retained_source(db, run, tmp_path, quota=quota)
            rows = [
                RunEvent(
                    id=uuid4(),
                    run_id=run.id,
                    event_type=source_label,
                    event_ts_utc=run.origin_ts_utc + timedelta(hours=hour),
                )
                for source_label, hour in events
            ]
            db.add_all(rows)
            run_id, event_ids = str(run.id), [str(row.id) for row in rows]
            db.commit()
        return run_id, event_ids

    def publish_cells(run_ids):
        version_id = _versions(client, experiment_id)["At induction"]["active_spec"]["id"]
        admitted = _recompute(
            client, experiment_id, {"run_ids": run_ids, "spec_version_ids": [version_id]}
        )
        assert admitted.status_code == 202, admitted.text
        for _ in run_ids:
            publish_claimed_response(
                engine,
                claim_response(engine),
                database_url=guarded_database.database_url,
                storage_root=tmp_path,
            )
        return read_cells()

    def read_cells():
        matrix = client.get(f"/api/experiments/{experiment_id}/matrix")
        assert matrix.status_code == 200, matrix.text
        return {row["id"]: row["cells"][0] for row in matrix.json()["rows"]}

    response = StudyResponse.model_validate_json(
        '{"label":"At induction","position":1,"is_primary":true,"metric_code":"synthetic_titer",'
        '"unit":"g/L-synthetic","method":"event_value:v1",'
        '"window":{"kind":"event","event_kind":"induction","selection":"exact"}}'
    ).upsert(str(catalogue["metric_id"]), str(catalogue["unit_id"]))
    return client, experiment_id, response, add_run, publish_cells, read_cells


def test_a_corpus_event_spec_resolves_by_kind_with_no_fallback(
    event_window_study, alternate_induction_label
):
    client, experiment_id, response, add_run, publish_cells, _ = event_window_study
    unique, _ = add_run("One induction", [(alternate_induction_label, 11), ("inoculation", 10)])
    absent, _ = add_run(
        "No induction", [("inoculation", 10), ("production_start", 11)], quota=False
    )
    repeated, _ = add_run(
        "Two inductions", [(alternate_induction_label, 10), ("induction", 11)], quota=False
    )
    created = _put_responses(client, experiment_id, {"responses": [response]})
    assert created.status_code == 200, created.text

    cells = publish_cells([unique, absent, repeated])

    assert cells[unique]["scalar"]["value"] == 3
    assert (cells[absent]["scalar"]["outcome"], cells[absent]["scalar"]["reason"]) == (
        "missing",
        "event_missing",
    )
    assert (cells[repeated]["scalar"]["outcome"], cells[repeated]["scalar"]["reason"]) == (
        "ambiguous",
        "event_repeated",
    )


def test_an_event_binding_refuses_another_kind_and_stales_on_reclassification(
    event_window_study, alternate_induction_label
):
    client, experiment_id, response, add_run, publish_cells, read_cells = event_window_study
    run_id, (event_id,) = add_run("Bound event", [(alternate_induction_label, 11)])
    binding = {"run_id": run_id, "event_id": event_id}
    response["spec"]["selection"]["window"]["event"] = {
        "policy": "explicit_per_run:v1",
        "bindings": [binding],
    }
    body = {"responses": [response]}
    for code in ("event_kind_required", "event_kind_mismatch"):
        refused = _put_responses(client, experiment_id, body)
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"]["errors"] == [
            {
                "pointer": "/responses/0/spec/selection/window/event/bindings/0/event_kind",
                "code": code,
            }
        ]
        binding["event_kind"] = "inoculation"
    binding["event_kind"] = "induction"
    created = _put_responses(client, experiment_id, body)
    assert created.status_code == 200, created.text
    before = publish_cells([run_id])[run_id]
    assert before["freshness"] == "current" and before["scalar"]["value"] == 3

    response_id = before["response_id"]
    history_path = f"/api/experiments/{experiment_id}/responses/{response_id}/history"

    def choices():
        result = client.get(history_path, params={"run_id": run_id})
        assert result.status_code == 200, result.text
        return [
            {choice["key"]: choice for choice in entry["science"]["choices"]}
            for entry in result.json()["entries"]
        ]

    [original] = choices()
    assert original["event_type"]["value"] == "IPTG addition"
    assert original["event_kind"]["value"] == "induction"
    assert original["event_kind"]["origin"] == {
        "kind": "default",
        "rule_id": "event_kind_from_label",
        "rule_version": 1,
        "facts": [{"name": "event_source_label", "value": "IPTG addition"}],
    }
    assert original["event_value_tolerance"]["origin"]["facts"] == [
        {"name": "event_selection", "value": "exact"}
    ]

    updated = client.patch(
        f"/api/runs/{run_id}/events/{event_id}",
        json={"event_kind": "inoculation"},
        headers={
            "Idempotency-Key": str(uuid4()),
            "If-Match": f'"run:{run_id}:{before["run_data_revision"]}"',
        },
    )
    assert updated.status_code == 200, updated.text
    stale = read_cells()[run_id]
    assert (stale["freshness"], stale["freshness_reasons"]) == ("stale", ["run_changed"])

    after = publish_cells([run_id])[run_id]
    assert after["freshness"] == "current"
    assert (after["scalar"]["outcome"], after["scalar"]["reason"], after["scalar"]["value"]) == (
        "missing",
        "event_kind_mismatch",
        None,
    )
    current, previous = choices()
    assert previous == original
    assert current["event_kind"]["value"] == "inoculation"
    assert current["event_kind"]["origin"]["kind"] == "person"
    assert current["event_kind"]["origin"]["level"] == "run"
    assert set(after["non_default_choices"]) == {"response_window", "event_kind"}


def test_new_and_edited_specs_refuse_the_source_label_selector(event_window_study):
    client, experiment_id, response, *_ = event_window_study
    window = response["spec"]["selection"]["window"]
    valid = window["event"]
    for editing in (False, True):
        if editing:
            window["event"] = valid
            written = _put_responses(client, experiment_id, {"responses": [response]})
            assert written.status_code == 200, written.text
            response["id"] = _versions(client, experiment_id)["At induction"]["id"]
        window["event"] = {"policy": "unique_event_type:v1", "event_type": "induction"}
        refused = _put_responses(client, experiment_id, {"responses": [response]})
        assert refused.status_code == 422, refused.text
        (error,) = refused.json()["detail"]["errors"]
        assert error["pointer"] == "/responses/0/spec/selection/window/event/policy"
        assert "unique_event_kind:v1" in error["message"]


def test_an_event_span_publishes_only_the_runs_with_ordered_unique_events(event_window_study):
    client, experiment_id, response, add_run, publish_cells, _ = event_window_study
    valid, (opening, _) = add_run("Ordered", [("inoculation", 10), ("feed_start", 11)])
    reverse, (late_opening, _) = add_run(
        "Reversed", [("inoculation", 12), ("feed_start", 11)], quota=False
    )
    missing, (lone_opening,) = add_run("No feed", [("inoculation", 10)], quota=False)
    repeated, (first, *_) = add_run(
        "Repeated feed",
        [("inoculation", 10), ("feed_start", 11), ("feed_start", 12)],
        quota=False,
    )
    response["spec"]["calculation"] = {"method": "sample_mean:v1"}
    response["spec"]["selection"]["window"] = {
        "kind": "event_span",
        "start": {
            "policy": "explicit_per_run:v1",
            "bindings": [
                {"run_id": run_id, "event_id": event_id, "event_kind": "inoculation"}
                for run_id, event_id in (
                    (valid, opening),
                    (reverse, late_opening),
                    (missing, lone_opening),
                    (repeated, first),
                )
            ],
        },
        "end": {"policy": "unique_event_kind:v1", "event_kind": "bad_catalog_code"},
    }
    body = {"responses": [response]}
    refused = _put_responses(client, experiment_id, body)
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["errors"] == [
        {
            "pointer": "/responses/0/spec/selection/window/end/event_kind",
            "code": "event_kind_unknown",
        }
    ]
    response["spec"]["selection"]["window"]["end"]["event_kind"] = "feed_start"
    created = _put_responses(client, experiment_id, body)
    assert created.status_code == 200, created.text

    cells = publish_cells([valid, reverse, missing, repeated])
    assert cells[valid]["scalar"]["value"] == 2
    for run_id, outcome, reason in (
        (reverse, "incompatible", "event_span_reversed"),
        (missing, "missing", "event_missing"),
        (repeated, "ambiguous", "event_repeated"),
    ):
        scalar = cells[run_id]["scalar"]
        assert (scalar["outcome"], scalar["reason"], scalar["value"]) == (outcome, reason, None)
