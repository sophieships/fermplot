"""Effects artifacts pin the published fit and its contributing response cells."""

import json
from dataclasses import replace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import transaction_budget
from app.db.seeds.workspaces import (
    COMPANY_HISTORY_ID,
    COMPANY_SCIENTIST_USER_ID,
    DEVELOPMENT_SANDBOX_ID,
)
from app.models.domain import Artifact, ArtifactMaterialization, ArtifactVersion, Board, Run
from app.models.effects_captures import ExperimentEffectsCapture
from app.services import artifacts, starter_templates
from app.services.effects.fit import model as effects_model
from app.services.effects.retained import inputs as study_effects_inputs
from app.services.effects.retained import read as effects_read
from tests.analysis_plan_fixtures import (
    StudyCase,
    add_other_response,
    effects_artifact_spec,
    set_retained_peak,
)
from tests.analysis_plan_fixtures import enable_effects_artifacts as enable_effects_artifacts
from tests.analysis_plan_fixtures import study as study
from tests.artifact_fixtures import (
    _board,
    _create,
    _created_artifact,
    _detail,
    _instantiate,
    _markdown_spec,
    _preview,
)
from tests.migration_fixtures import _refused
from tests.planning_fixtures import _planning_role
from tests.report_publication_fixtures import BOARD, _pin, _place, _publish, _published
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.test_analysis_plans_api import _new_experiment
from tests.test_effects_captures_api import _capture_path, _complete
from tests.test_study_effects_split_plot_api import SPLIT_PLOT
from tests.test_study_effects_split_plot_api import split_plot as split_plot

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("enable_effects_artifacts")]

SEEDED = StudyCase(values="seeded")


def _head(study, artifact_id):
    return _detail(study, artifact_id)["head_materialization"]


def _command(study, artifact_id, operation, body):
    root = f"/api/artifacts/{artifact_id}"
    return study.client.post(
        f"{root}/{operation}",
        headers={
            "Idempotency-Key": str(uuid4()),
            "If-Match": study.client.get(root).headers["ETag"],
        },
        json=body,
    )


def _counts(study):
    with Session(study.engine) as db:
        return tuple(
            db.scalar(select(func.count()).select_from(table))
            for table in (
                Artifact,
                ArtifactVersion,
                ArtifactMaterialization,
                ExperimentEffectsCapture,
            )
        )


def _invalidate(study, run_id):
    with Session(study.engine) as db, db.begin():
        db.get_one(Run, run_id).data_revision += 1


def _bump_model(monkeypatch, *, split=False):
    name = "STUDY_MODEL_VERSION" if split else "INDEPENDENT_MODEL_VERSION"
    for module in (effects_model, effects_read):
        monkeypatch.setattr(module, name, getattr(module, name) + 1)


@pytest.mark.parametrize("study", [SEEDED], indirect=True)
def test_effects_artifact_fit_can_outlast_the_snapshot_budget(study, monkeypatch):
    spec = effects_artifact_spec(study)
    expected = _head(study, _created_artifact(study, spec))

    elapsed = 0
    fit = study_effects_inputs.study_effects

    def fit_after_clock_jump(*args, **kwargs):
        nonlocal elapsed
        elapsed += 3600
        return fit(*args, **kwargs)

    monkeypatch.setattr(transaction_budget, "monotonic", lambda: elapsed)
    monkeypatch.setattr(study_effects_inputs, "study_effects", fit_after_clock_jump)

    actual = _head(study, _created_artifact(study, spec))

    assert elapsed == 3600
    assert actual["payload"] == expected["payload"]
    assert actual["payload_hash"] == expected["payload_hash"]
    assert actual["input_vector_hash"] == expected["input_vector_hash"]


@pytest.mark.parametrize("study", [SEEDED], indirect=True)
def test_template_previews_and_publishes_effects_after_the_shared_snapshot(study, monkeypatch):
    spec = effects_artifact_spec(study)
    base = starter_templates.named_template("study-response-review:v4")
    table, indicator, narrative = base.items
    effects = replace(
        indicator,
        kind="effects:v1",
        spec={
            **spec,
            "experiment_id": {"$slot": "experiment_id"},
            "response_id": {"$slot": "response_id"},
        },
    )
    monkeypatch.setitem(
        starter_templates._BY_KEY, base.key, replace(base, items=(effects, table, narrative))
    )
    bindings = {
        "experiment_id": spec["experiment_id"],
        "response_id": spec["response_id"],
        "title": "Effects review",
        "narrative": "Compare the fitted response to the response table.",
    }

    elapsed = 0
    fit = study_effects_inputs.study_effects

    def fit_after_clock_jump(*args, **kwargs):
        nonlocal elapsed
        elapsed += 3600
        return fit(*args, **kwargs)

    monkeypatch.setattr(transaction_budget, "monotonic", lambda: elapsed)
    monkeypatch.setattr(study_effects_inputs, "study_effects", fit_after_clock_jump)

    direct = study.client.post("/api/artifacts/preview", json={"spec": spec})
    assert direct.status_code == 200, direct.text
    preview = _preview(study, base.key, bindings)
    assert preview.status_code == 200, preview.text
    assert _counts(study) == (0, 0, 0, 0)
    previewed, table_read, narrative_read = preview.json()["items"]
    assert previewed["payload"] == direct.json()["payload"]
    assert preview.json()["total_payload_bytes"] == sum(
        item["payload_bytes"] for item in (previewed, table_read, narrative_read)
    )

    published = _instantiate(study, base.key, bindings)
    assert published.status_code == 201, published.text
    board = _board(study, published.json()["result"]["id"])
    assert [item["item_key"] for item in board["items"]] == [
        effects.item_key,
        table.item_key,
        narrative.item_key,
    ]
    saved = _head(study, board["items"][0]["artifact_id"])["payload"]
    assert saved["response"] == previewed["payload"]["response"]
    assert saved["cause"] == "artifact"
    assert elapsed == 3 * 3600


@pytest.mark.parametrize(
    "study", [SEEDED, StudyCase("lenth", values="seeded")], ids=["raw", "lenth"], indirect=True
)
def test_saving_a_fit_pins_the_live_outcome_and_reuses_the_capture_and_refresh(study):
    live = study.effects()
    spec = effects_artifact_spec(study)
    preview = study.client.post("/api/artifacts/preview", json={"spec": spec})
    assert preview.status_code == 200, preview.text
    assert preview.json()["payload"]["response"] == live
    assert _counts(study) == (0, 0, 0, 0)

    artifact_id = _created_artifact(study, spec)
    head = _head(study, artifact_id)
    assert head["freshness"] == {
        "data_state": "fresh",
        "definition_state": "current",
        "render_state": "supported",
        "reasons": [],
    }
    payload = head["payload"]
    assert payload["response"] == live
    assert payload["analysis_plan_revision"] == live["analysis_plan_revision"]
    assert payload["convention_version"] == live["convention_version"]
    assert payload["model_version"] == live["fit"]["model_version"]
    assert payload["inputs_digest"] == live["inputs_digest"]
    assert payload["cause"] == "artifact"
    with Session(study.engine) as db:
        capture = db.get_one(ExperimentEffectsCapture, UUID(payload["capture_id"]))
        assert capture.cause == "artifact"
        assert json.loads(capture.payload) == live
    edges = head["input_manifest"]["dependencies"]
    assert {edge["run_id"] for edge in edges if edge["edge_kind"] == "response_result"} == {
        str(run_id) for run_id in study.run_ids
    }
    assert [edge["experiment_id"] for edge in edges if edge["edge_kind"] == "experiment"] == [
        str(study.experiment_id)
    ]
    assert [edge["capture_id"] for edge in edges if edge["edge_kind"] == "effects_capture"] == [
        payload["capture_id"]
    ]

    another = _created_artifact(study, spec)
    assert _head(study, another)["payload"] == payload
    refreshed = _command(study, artifact_id, "refresh", {})
    assert refreshed.status_code == 200, refreshed.text
    assert _head(study, artifact_id) == head
    assert _counts(study) == (2, 2, 2, 1)


@pytest.mark.parametrize("study", [SEEDED], indirect=True)
def test_saving_after_completion_keeps_the_first_capture_provenance(study):
    [capture] = _complete(study, acknowledge_incomplete=True, reason="No reference result")[
        "effects_captures"
    ]
    artifact_id = _created_artifact(study, effects_artifact_spec(study))
    payload = _head(study, artifact_id)["payload"]
    assert payload["capture_id"] == capture["id"]
    assert payload["cause"] == "completion"
    assert payload["response"] == capture["response"]
    assert _counts(study) == (1, 1, 1, 1)


@pytest.mark.parametrize("study", [SPLIT_PLOT], indirect=True)
@pytest.mark.parametrize(
    ("design", "split"),
    [
        ("independent", False),
        ("split", True),
        ("strata-only", True),
        ("labels-only", True),
        ("unexecuted", True),
        ("archived", True),
        ("validation", False),
        ("blank", False),
        ("retired", False),
    ],
)
def test_only_the_consumed_model_version_stales_effects(
    study, scalar_fixture, split_plot, design, split, monkeypatch
):
    declare, units, _ = split_plot
    if design == "split":
        declare()
    elif design == "strata-only":
        declare(labels=None)
    elif design != "independent":
        unit = units[-1]
        edit = {"id": unit["id"], "whole_plot_label": "P1"}
        if design == "validation":
            edit["design_role"] = "validation"
        if design == "blank":
            edit["sample_role"] = "blank"
        study.write("PUT", "/design-units", {"units": [edit]})
        run = unit["current_run_id"]
        if design in ("unexecuted", "retired"):
            study.write("POST", f"/runs/{run}/unassign", {"reason": "Lost execution"})
        if design == "retired":
            study.write("PUT", "/design-units", {"units": [{"id": unit["id"], "retire": True}]})
        if design == "archived":
            _planning_role(study.engine, scalar_fixture.actor, "admin")
            archived = study.client.delete(f"/api/runs/{run}", params={"change_reason": "cleanup"})
            assert archived.status_code == 200, archived.text
    artifact_id = _created_artifact(study, effects_artifact_spec(study))
    head = _head(study, artifact_id)
    payload = head["payload"]
    path = _capture_path(study, payload["capture_id"])
    capture = study.client.get(path).json()
    with monkeypatch.context() as other:
        _bump_model(other, split=not split)
        assert _head(study, artifact_id)["freshness"]["data_state"] == "fresh"

    _bump_model(monkeypatch, split=split)
    live = study.effects()
    assert live["inputs_digest"] != payload["inputs_digest"]
    stale = _detail(study, artifact_id)
    assert stale["artifact"]["freshness"]["data_state"] == "stale"
    assert stale["head_materialization"]["freshness"]["reasons"] == ["method_changed"]
    reviewed = study.client.post("/api/artifacts/review", json={"materialization_id": head["id"]})
    assert reviewed.status_code == 200, reviewed.text
    assert reviewed.json()["changes"] == ["method_changed"]
    assert reviewed.json()["effects"] == live

    refreshed = _command(study, artifact_id, "refresh", {})
    assert refreshed.status_code == 200, refreshed.text
    current = _head(study, artifact_id)
    assert current["freshness"]["data_state"] == "fresh"
    assert current["payload"]["response"] == live
    assert current["payload"]["capture_id"] != payload["capture_id"]
    assert study.client.get(path).json() == capture
    original = study.client.get(f"/api/artifact-materializations/{head['id']}").json()
    assert original["payload"] == payload
    assert original["payload_hash"] == head["payload_hash"]
    assert original["freshness"]["reasons"] == ["method_changed"]


def test_a_refusal_before_model_inputs_are_formed_still_reuses_its_capture(study, monkeypatch):
    units = study.client.get(study.root + "/design-units").json()["units"]
    study.write(
        "PUT",
        "/design-units",
        {
            "units": [
                {"id": u["id"], "replicate_kind": "grouped", "replicate_group": "Pair"}
                for u in units
                if u["position"] in (1, 3)
            ]
        },
    )
    artifact_id = _created_artifact(study, effects_artifact_spec(study))
    before = _head(study, artifact_id)
    assert before["payload"]["response"]["refusal"]["reason"] == "replicate_group_inconsistent"
    _bump_model(monkeypatch)
    assert _head(study, artifact_id)["freshness"]["data_state"] == "fresh"
    refreshed = _command(study, artifact_id, "refresh", {})
    assert refreshed.status_code == 200, refreshed.text
    assert _head(study, artifact_id) == before


@pytest.mark.parametrize("study", [SEEDED], indirect=True)
def test_cell_and_plan_changes_and_archival_leave_the_payload_frozen(study, scalar_fixture):
    artifact_id = _created_artifact(study, effects_artifact_spec(study))
    path = f"/api/artifact-materializations/{_head(study, artifact_id)['id']}"
    frozen = study.client.get(path).json()

    def assert_freshness(state, *reasons):
        read = study.client.get(path)
        assert read.status_code == 200, read.text
        evidence = read.json()
        assert evidence["freshness"]["data_state"] == state
        assert set(evidence["freshness"]["reasons"]) == set(reasons)
        assert json.dumps(evidence["payload"]) == json.dumps(frozen["payload"])
        assert evidence["payload_hash"] == frozen["payload_hash"]

    _invalidate(study, study.reference_id)
    assert_freshness("fresh")
    _invalidate(study, study.run_ids[0])
    assert_freshness("stale", "run_changed")
    study.refresh(study.run_ids[:1])
    assert_freshness("stale", "result_changed")
    study.write(
        "PUT",
        "/analysis-plan",
        {"document": {"schema_version": 1, "effects_model": "main_effects"}},
    )
    assert_freshness("stale", "result_changed", "analysis_plan_changed", "context_changed")

    _planning_role(study.engine, scalar_fixture.actor, "admin")
    study.write("POST", "/transitions", {"action": "archive", "reason": "Study archived"})
    assert_freshness(
        "unavailable", "result_changed", "analysis_plan_changed", "experiment_archived"
    )


@pytest.mark.parametrize("study", [("replicated-quadratic", "maximize")], indirect=True)
@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("first-result", "limited_response_not_fitted"),
        ("new-readings", "no_feasible_setting"),
    ],
)
def test_a_limited_result_stales_the_saved_search_refusal(study, change, reason):
    spec = effects_artifact_spec(study)
    limited = add_other_response(study, study.experiment_id, primary=False, method="min:v1")
    study.write(
        "PUT",
        "/analysis-plan",
        {
            "document": {
                "schema_version": 1,
                "effects_model": "full_quadratic",
                "constrain_candidates": True,
                "response_limits": [{"response_id": limited, "upper": 2}],
            }
        },
    )

    def record(minimum):
        with Session(study.engine) as db, db.begin():
            for index, (run_id, peak) in enumerate(
                zip(study.run_ids, (12, 14, 14, 16, 12, 14), strict=True)
            ):
                set_retained_peak(db, run_id, minimum + (0.05 if index % 2 else -0.05), hours=0)
                set_retained_peak(db, run_id, peak)
                db.get_one(Run, run_id).data_revision += 1

    first = change == "first-result"
    record(1 if first else 3)
    study.refresh(study.run_ids)
    study.refresh(study.run_ids[:-1] if first else study.run_ids, "Other response")
    artifact_id = _created_artifact(study, spec)
    saved = _head(study, artifact_id)
    assert saved["payload"]["response"]["fit"]["candidate_refusal"]["reason"] == reason
    assert saved["freshness"]["data_state"] == "fresh"

    if first:
        study.refresh(study.run_ids[-1:], "Other response")
    else:
        record(1)
        study.refresh(study.run_ids, "Other response")
    freshness = _head(study, artifact_id)["freshness"]
    assert freshness["data_state"] == "stale"
    # New readings also change each run, so Peak's own cells report run_changed until recomputed.
    assert freshness["reasons"] == ["result_changed", *([] if first else ["run_changed"])]

    if not first:
        study.refresh(study.run_ids)
    refreshed = _command(study, artifact_id, "refresh", {})
    assert refreshed.status_code == 200, refreshed.text
    current = _head(study, artifact_id)
    [candidate] = current["payload"]["response"]["fit"]["candidates"]
    assert candidate["limits"][0]["verdict"] == "pass"
    assert current["freshness"]["data_state"] == "fresh"
    original = study.client.get(f"/api/artifact-materializations/{saved['id']}").json()
    assert original["payload"] == saved["payload"]
    assert original["freshness"]["reasons"] == ["result_changed"]


def test_withheld_fit_refuses_every_write_without_publishing(study):
    spec = effects_artifact_spec(study)
    assert study.effects()["outcome"] == "withheld"

    def refused(answer):
        assert answer.status_code == 409, answer.text
        assert answer.json()["detail"] == {
            "code": "artifact_effects_results_not_current",
            "message": "The response's results must be current before saving Effects.",
        }

    refused(_create(study, spec))
    assert _counts(study) == (0, 0, 0, 0)

    study.refresh(study.run_ids)
    artifact_id = _created_artifact(study, spec)
    before = _head(study, artifact_id)
    _invalidate(study, study.run_ids[0])
    refused(_command(study, artifact_id, "refresh", {}))
    refused(_command(study, artifact_id, "versions", {"spec": {**spec, "title": "New title"}}))
    assert _counts(study) == (1, 1, 1, 1)
    assert _head(study, artifact_id)["payload_hash"] == before["payload_hash"]


@pytest.mark.parametrize("study", ["quadratic-saturated"], indirect=True)
def test_a_refused_fit_is_saved_and_a_retired_response_is_unavailable(study):
    study.write(
        "PUT",
        "/analysis-plan",
        {"document": {"schema_version": 1, "effects_model": "full_quadratic"}},
    )
    study.refresh(study.run_ids)
    live = study.effects()
    assert live["outcome"] == "refused"
    artifact_id = _created_artifact(study, effects_artifact_spec(study))
    assert _head(study, artifact_id)["payload"]["response"] == live

    study.write("PUT", "/responses", {"responses": [{"id": live["response_id"], "retire": True}]})
    head = _head(study, artifact_id)
    assert head["payload"]["response"] == live
    assert head["freshness"]["data_state"] == "unavailable"
    assert "source_removed" in head["freshness"]["reasons"]


@pytest.mark.parametrize("study", [SEEDED], indirect=True)
def test_capture_edge_and_reads_are_workspace_scoped(study, api_client, principal_factory):
    artifact_id = _created_artifact(study, effects_artifact_spec(study))
    head = _head(study, artifact_id)
    outsider = api_client(
        principal=principal_factory(
            "scientist",
            id=COMPANY_SCIENTIST_USER_ID,
            principal_type="user",
            roles=["scientist"],
            workspace_id=COMPANY_HISTORY_ID,
        )
    )
    for path in (f"/api/artifacts/{artifact_id}", f"/api/artifact-materializations/{head['id']}"):
        hidden = outsider.get(path)
        assert hidden.status_code == 404
        assert hidden.json() == {"detail": {"code": "not_found"}}

    foreign_experiment = _new_experiment(outsider)
    foreign_artifact = outsider.post(
        "/api/artifacts",
        headers={"Idempotency-Key": str(uuid4())},
        json={"spec": _markdown_spec()},
    )
    assert foreign_artifact.status_code == 201, foreign_artifact.text
    foreign = outsider.get(f"/api/artifacts/{foreign_artifact.json()['result']['id']}").json()
    manifest = foreign["head_materialization"]["input_manifest"]
    assert _refused(
        study.engine,
        """
        INSERT INTO artifact_dependencies
            (manifest_id, ordinal, workspace_id, edge_kind, capture_id, experiment_id, response_id)
        VALUES (:manifest, 0, :workspace, 'effects_capture', :capture, :experiment, :response)
        """,
        {
            "manifest": manifest["id"],
            "workspace": COMPANY_HISTORY_ID,
            "capture": head["payload"]["capture_id"],
            "experiment": foreign_experiment,
            "response": head["payload"]["response"]["response_id"],
        },
    ) == ("23503", "artifact_dependencies_effects_capture_fkey")


@pytest.mark.parametrize("study", [SEEDED], indirect=True)
def test_a_document_board_publishes_effects_and_its_retained_inputs(
    study, scalar_fixture, monkeypatch
):
    monkeypatch.setenv("FEATURE_REPORTS_ENABLED", "true")
    artifact = _detail(study, _created_artifact(study, effects_artifact_spec(study)))
    head = artifact["head_materialization"]
    with Session(study.engine) as db, db.begin():
        db.add(
            Board(
                id=BOARD,
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                title="Effects",
                state="active",
                record_revision=1,
                item_count=0,
                principal_id=scalar_fixture.actor.id,
                principal_type="user",
                actor_name="Scientist",
                credential_kind="development",
            )
        )
    items = [_pin("effects", artifact["artifact"], head)]
    _place(study, items)
    publication_id = _published(study, items).json()["result"]["id"]
    published = study.client.get(f"/api/report-publications/{publication_id}")
    assert published.status_code == 200, published.text
    manifest = published.json()["manifest"]
    assert manifest["items"][0]["payload"] == head["payload"]
    assert len(manifest["evidence"]["sources"]) == len(study.run_ids)

    _bump_model(monkeypatch)
    historical = study.client.get(f"/api/report-publications/{publication_id}").json()
    assert historical["manifest"] == manifest
    assert historical["publication"]["source_status"]["source_state"] == "newer"
    assert historical["publication"]["source_status"]["reasons"] == ["method_changed"]
    refused = _publish(study, items)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "publication_inputs_changed"
    assert refused.json()["detail"]["reasons"] == ["method_changed"]


@pytest.mark.parametrize("study", [SEEDED], indirect=True)
@pytest.mark.parametrize("change", ["result", "model"])
def test_a_change_between_preparation_and_the_fence_publishes_nothing(study, monkeypatch, change):
    spec = effects_artifact_spec(study)
    prepare = artifacts.prepare

    def prepare_then_change(*args, **kwargs):
        prepared = prepare(*args, **kwargs)
        if change == "result":
            _invalidate(study, study.run_ids[0])
        else:
            _bump_model(monkeypatch)
        return prepared

    monkeypatch.setattr(artifacts, "prepare", prepare_then_change)
    refused = _create(study, spec)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == {"code": "inputs_changed"}
    assert _counts(study) == (0, 0, 0, 0)
