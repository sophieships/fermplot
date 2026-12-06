"""Analysis plan pins, revisions, and their provenance through workspace commands."""

from datetime import datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    Experiment,
    ExperimentChange,
    ExperimentDesignUnit,
    ExperimentResponseResult,
    FactorDefinition,
    FactorDefinitionVersion,
    Workspace,
)
from tests.migration_fixtures import _refused
from tests.planning_fixtures import (
    _binding_command,
    _counts,
    _create,
    _design_edit,
    _duplicate_command,
    _execution_rows,
    _move_request,
    _planning_role,
    _transition,
)
from tests.planning_fixtures import planning as planning
from tests.response_fixtures import (
    _etag,
    _put_responses,
    _spec,
    claim_response,
    publish_under_second_plan,
    run_claimed,
)
from tests.response_fixtures import responses as responses
from tests.response_fixtures import retained_study as retained_study

pytestmark = pytest.mark.integration

EMPTY = {"schema_version": 1}
BEST = {"schema_version": 1, "primary_question": "best_condition"}
DIFFERENCE = {"schema_version": 1, "primary_question": "difference_from_control"}
FACTORS = {"factors": [{"name": "pH", "kind": "numeric", "dimensionless": True, "position": 1}]}
CONTROL = {"units": [{"sample_role": "control", "position": 1}]}


def _new_experiment(client):
    result = _create(client, key=str(uuid4()))
    assert result.status_code == 201, result.text
    return result.json()["result"]["id"]


def _read(client, experiment_id, **params):
    response = client.get(f"/api/experiments/{experiment_id}/analysis-plan", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _revise(client, experiment_id, document, **fields):
    return _design_edit(client, experiment_id, "analysis-plan", {"document": document, **fields})


def _version_two(engine):
    with engine.begin() as connection:
        connection.exec_driver_sql("""
            INSERT INTO analysis_convention_versions (version, document, document_digest, reason, actor_name)
            SELECT 2, document, document_digest, 'Reviewed again', 'Reviewer'
            FROM analysis_convention_versions WHERE version = 1
        """)


def _response_batch(catalogue):
    return {
        "responses": [
            {
                "label": "Titer",
                "position": 1,
                "is_primary": True,
                "objective": "maximize",
                "spec": _spec(catalogue),
            }
        ]
    }


def _foreign_experiment(engine):
    workspace_id, experiment_id = uuid4(), uuid4()
    with Session(engine) as db:
        db.add(Workspace(id=workspace_id, name="Other lab", slug="other-lab"))
        db.flush()
        db.add(Experiment(id=experiment_id, workspace_id=workspace_id, name="Other design"))
        db.commit()
    return experiment_id


@pytest.mark.core
def test_first_design_edit_pins_the_current_convention(planning):
    client, engine, actor = planning
    old = _new_experiment(client)
    assert _read(client, old)["current"] is None
    edited = _design_edit(client, old, "factors", FACTORS)
    assert edited.status_code == 200, edited.text
    first = _read(client, old)["current"]
    assert (first["revision"], first["cause"], first["document"]) == (1, "first_use", EMPTY)
    assert first["first_use_operation"] == "experiment.factors.edit"
    assert first["actor_principal_id"] == str(actor.id)

    _version_two(engine)
    current = _new_experiment(client)
    assert _read(client, current)["revisions"] == []
    edited = _design_edit(client, current, "factors", FACTORS)
    assert edited.status_code == 200, edited.text
    assert _read(client, current)["current"]["convention_version"] == 2
    edited = _design_edit(client, old, "design-units", CONTROL)
    assert edited.status_code == 200, edited.text
    old_analysis_plan = _read(client, old)
    assert old_analysis_plan["current_convention_version"] == 2
    assert old_analysis_plan["current"]["convention_version"] == 1
    assert old_analysis_plan["total"] == 1


@pytest.mark.parametrize(
    "command", ["units.edit", "conditions.edit", "runs.bind", "runs.move", "start"]
)
def test_design_and_lifecycle_commands_pin_on_first_use(planning, command):
    client, engine, _ = planning
    experiment_id = _new_experiment(client)
    source_id = None
    if command == "units.edit":
        result = _design_edit(client, experiment_id, "design-units", CONTROL)
    elif command == "conditions.edit":
        factor_id, unit_id = uuid4(), uuid4()
        scope = {"workspace_id": DEVELOPMENT_SANDBOX_ID, "experiment_id": UUID(experiment_id)}
        with Session(engine) as db:
            db.add(FactorDefinition(id=factor_id, kind="numeric", name="pH", position=1, **scope))
            db.add(ExperimentDesignUnit(id=unit_id, sample_role="control", position=1, **scope))
            db.flush()
            db.add(
                FactorDefinitionVersion(
                    factor_id=factor_id,
                    kind="numeric",
                    name="pH",
                    dimensionless=True,
                    version=1,
                    **scope,
                )
            )
            db.commit()
        result = _design_edit(
            client,
            experiment_id,
            "conditions",
            {
                "assignments": [
                    {
                        "factor_id": str(factor_id),
                        "unit_id": str(unit_id),
                        "kind": "planned",
                        "value_numeric": "6.5",
                    }
                ]
            },
        )
    elif command == "runs.bind":
        run_id = _execution_rows(engine)[0]
        result = _binding_command(
            client,
            experiment_id,
            {"bindings": [{"run_id": run_id, "unit": {"sample_role": "control"}}]},
        )
    elif command == "runs.move":
        source_id = _new_experiment(client)
        run_id = _execution_rows(engine, experiment_id=UUID(source_id))[0]
        result, _ = _move_request(
            client,
            [
                {
                    "run_id": run_id,
                    "expected_home_experiment_id": source_id,
                    "experiment_id": experiment_id,
                    "unit": {"sample_role": "treatment"},
                }
            ],
        )
    else:
        result = _transition(client, experiment_id, {"action": "start"})
    assert result.status_code == 200, result.text
    first = _read(client, experiment_id)["current"]
    assert first["revision"] == first["convention_version"] == 1
    assert first["first_use_operation"] == f"experiment.{command}"
    if source_id is not None:
        source_first = _read(client, source_id)["current"]
        assert source_first["revision"] == 1
        assert source_first["first_use_operation"] == "experiment.runs.move"


def test_response_write_pins_and_the_required_question_clears_when_saved(responses):
    client, _, _, catalogue = responses
    experiment_id = _new_experiment(client)
    edited = _put_responses(client, experiment_id, _response_batch(catalogue))
    assert edited.status_code == 200, edited.text
    initial = _read(client, experiment_id)
    assert initial["current"]["first_use_operation"] == "experiment.responses.write"
    assert initial["current"]["revision"] == initial["current"]["convention_version"] == 1
    assert initial["missing_declarations"] == []

    units = _design_edit(client, experiment_id, "design-units", CONTROL)
    assert units.status_code == 200, units.text
    assert _read(client, experiment_id)["missing_declarations"] == ["primary_question"]
    assert _revise(client, experiment_id, DIFFERENCE).status_code == 200
    assert _read(client, experiment_id)["missing_declarations"] == []


def test_first_revision_and_duplicate_keep_separate_pins_and_history(planning):
    client, engine, _ = planning
    source = _new_experiment(client)
    edited = _revise(client, source, BEST)
    assert edited.status_code == 200, edited.text
    assert edited.json()["result"]["record_revision"] == "2"
    assert edited.json()["result"]["context_revision"] == "2"
    history = _read(client, source)
    assert [row["revision"] for row in history["revisions"]] == [2, 1]
    assert history["revisions"][1]["first_use_operation"] == "experiment.analysis_plan.revise"
    assert history["revisions"][1]["document"] == EMPTY

    _version_two(engine)
    duplicated = _duplicate_command(client, source, {"name": "Copied design"})
    assert duplicated.status_code == 201, duplicated.text
    destination = duplicated.json()["result"]["id"]
    copy = _read(client, destination)["current"]
    assert copy["id"] != history["current"]["id"]
    assert (copy["revision"], copy["convention_version"], copy["document"]) == (1, 2, BEST)
    assert copy["first_use_operation"] == "experiment.duplicate"
    assert _read(client, source)["current"]["convention_version"] == 1

    page = _read(client, source, limit=1, offset=1)
    assert (page["total"], page["limit"], page["offset"]) == (2, 1, 1)
    assert page["current"]["revision"] == 2
    assert [row["revision"] for row in page["revisions"]] == [1]
    assert _read(client, source, limit=1)["revisions"][0]["changed_fields"] == [
        {"path": "/document/primary_question", "before": None, "after": "best_condition"}
    ]


def test_revisions_mark_published_results_corrections_and_convention_adoption(retained_study):
    study = retained_study
    client, experiment_id = study.client, study.experiment_id
    before = _revise(client, experiment_id, BEST)
    assert before.status_code == 200, before.text
    row = _read(client, experiment_id)["current"]
    assert row["after_results"] is False
    assert row["results_evidence"] == {}

    invalid = _revise(client, experiment_id, DIFFERENCE, correction=True, correction_evidence=" \t")
    assert invalid.status_code == 422
    assert invalid.json()["detail"]["code"] == "analysis_plan_correction_evidence_required"

    claim = claim_response(study.engine)
    assert run_claimed(claim, database_url=study.database_url, storage_root=study.root) is None
    publication_time = select(ExperimentResponseResult.published_at).where(
        ExperimentResponseResult.experiment_id == experiment_id
    )
    with Session(study.engine) as db:
        first_result_at = db.scalars(publication_time).one()

    edited = _revise(
        client,
        experiment_id,
        DIFFERENCE,
        correction=True,
        correction_evidence="The protocol specifies a control comparison.",
        reason="Transcription error",
    )
    assert edited.status_code == 200, edited.text
    row = _read(client, experiment_id)["current"]
    assert row["after_results"] and row["correction"]
    assert row["correction_evidence"] == "The protocol specifies a control comparison."
    assert row["reason"] == "Transcription error"
    assert set(row["results_evidence"]) == {study.response_id}
    evidence = row["results_evidence"][study.response_id]
    assert evidence["result_count"] == 1
    assert datetime.fromisoformat(evidence["first_result_at"]) == first_result_at
    assert row["actor_principal_id"] == str(study.principal_id)

    publish_under_second_plan(study)
    _version_two(study.engine)
    refused = _revise(client, experiment_id, DIFFERENCE, convention_version=1)
    assert refused.status_code == 422
    assert refused.json()["detail"]["code"] == "analysis_convention_version_not_current"
    adopted = _revise(client, experiment_id, DIFFERENCE, convention_version=2)
    assert adopted.status_code == 200, adopted.text
    row = _read(client, experiment_id)["current"]
    assert row["revision"] == 4 and row["after_results"] and not row["correction"]
    assert row["changed_fields"] == [{"path": "/convention_version", "before": 1, "after": 2}]
    evidence = row["results_evidence"][study.response_id]
    assert evidence["result_count"] == 1

    with Session(study.engine) as db:
        replaced_at = db.scalars(publication_time).one()
        assert first_result_at < replaced_at
        assert datetime.fromisoformat(evidence["first_result_at"]) == replaced_at
        change = db.scalars(
            select(ExperimentChange).where(
                ExperimentChange.experiment_id == experiment_id,
                ExperimentChange.record_revision
                == int(adopted.json()["result"]["record_revision"]),
            )
        ).one()
        assert change.before_snapshot is not None
        assert change.before_snapshot["analysis_plan"]["convention_version"] == 1
        assert change.after_snapshot["analysis_plan"]["convention_version"] == 2


@pytest.mark.parametrize("pinned", [False, True])
def test_noop_only_writes_its_receipt(planning, pinned):
    client, engine, _ = planning
    experiment_id = _new_experiment(client)
    if pinned:
        assert _design_edit(client, experiment_id, "factors", FACTORS).status_code == 200
    before = _counts(engine)
    etag = _etag(client, experiment_id)
    existing = _read(client, experiment_id)["total"]
    result = _revise(client, experiment_id, {"schema_version": 1, "primary_question": None})
    assert result.status_code == 200, result.text
    assert result.headers["ETag"] == etag
    assert _read(client, experiment_id)["total"] == existing
    experiments, changes, receipts, audits = _counts(engine)
    assert (experiments, changes, receipts, audits) == (
        before[0],
        before[1],
        before[2] + 1,
        before[3],
    )


def test_completed_experiment_refuses_until_reopened(planning):
    client, engine, _ = planning
    experiment_id = _new_experiment(client)
    run_id = _execution_rows(engine)[0]
    binding = _binding_command(
        client,
        experiment_id,
        {"bindings": [{"run_id": run_id, "unit": {"sample_role": "control"}}]},
    )
    assert binding.status_code == 200, binding.text
    completed = _transition(
        client,
        experiment_id,
        {
            "action": "complete",
            "conclusion": "Ready to close",
            "acknowledge_incomplete": True,
            "reason": "No response calculations",
        },
    )
    assert completed.status_code == 200, completed.text
    refused = _revise(client, experiment_id, BEST)
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "experiment_not_editable"
    reopened = _transition(client, experiment_id, {"action": "reopen", "reason": "Review needed"})
    assert reopened.status_code == 200, reopened.text
    assert _revise(client, experiment_id, BEST).status_code == 200


def test_revise_enforces_scope_preconditions_and_replay(planning):
    client, engine, actor = planning
    experiment_id = _new_experiment(client)
    path = f"/api/experiments/{experiment_id}/analysis-plan"
    headers = {
        "If-Match": _etag(client, experiment_id),
        "Idempotency-Key": "analysis-first-revision",
    }
    body = {"document": BEST}
    missing = client.put(path, headers={"If-Match": headers["If-Match"]}, json=body)
    assert missing.status_code == 422
    assert missing.json()["detail"]["code"] == "idempotency_key_required"
    no_precondition = client.put(
        path, headers={"Idempotency-Key": headers["Idempotency-Key"]}, json=body
    )
    assert no_precondition.status_code == 428
    assert no_precondition.json()["detail"]["code"] == "precondition_required"

    edited = client.put(path, headers=headers, json=body)
    assert edited.status_code == 200, edited.text
    replay = client.put(path, headers=headers, json=body)
    assert replay.status_code == 200 and replay.headers["Command-Replayed"] == "true"
    assert replay.json()["receipt_id"] == edited.json()["receipt_id"]
    stale = client.put(path, headers={**headers, "Idempotency-Key": str(uuid4())}, json=body)
    assert stale.status_code == 412
    assert stale.json()["detail"]["current_record_revision"] == "2"
    assert _read(client, experiment_id)["total"] == 2

    foreign = f"/api/experiments/{_foreign_experiment(engine)}/analysis-plan"
    for refused in (client.get(foreign), client.put(foreign, headers=headers, json=body)):
        assert refused.status_code == 404 and refused.json()["detail"]["code"] == "not_found"
    _planning_role(engine, actor, "viewer")
    assert _revise(client, experiment_id, DIFFERENCE).status_code == 403
    assert _read(client, experiment_id)["current"]["document"] == BEST


@pytest.mark.parametrize(
    "body",
    [
        {"document": {"schema_version": True}},
        {"document": {"schema_version": 1, "undocumented": "value"}},
        {"document": BEST, "after_results": False},
    ],
)
def test_analysis_plan_request_rejects_unknown_keys_and_coercion(planning, body):
    client, _, _ = planning
    result = _design_edit(client, _new_experiment(client), "analysis-plan", body)
    assert result.status_code == 422


def test_database_retains_revisions_and_checks_workspaces(planning):
    client, engine, _ = planning
    experiment_id = _new_experiment(client)
    assert _design_edit(client, experiment_id, "factors", FACTORS).status_code == 200
    row = _read(client, experiment_id)["current"]
    for mutation in (
        "UPDATE experiment_analysis_plan_revisions SET reason = 'rewritten' WHERE id = :id",
        "DELETE FROM experiment_analysis_plan_revisions WHERE id = :id",
    ):
        assert _refused(engine, mutation, {"id": row["id"]})[0] == "23514"

    outcome = _refused(
        engine,
        """
        INSERT INTO experiment_analysis_plan_revisions (
            workspace_id, experiment_id, revision, document, document_digest, convention_version_id,
            cause, first_use_operation, after_results, results_evidence, correction
        )
        SELECT workspace_id, :foreign, 1, document, document_digest, convention_version_id,
            'first_use', 'backfill', false, '{}'::jsonb, false
        FROM experiment_analysis_plan_revisions WHERE id = :id
        """,
        {"id": row["id"], "foreign": _foreign_experiment(engine)},
    )
    assert outcome[0] == "23503"


@pytest.mark.parametrize("first_use", [False, True])
def test_database_refuses_an_authored_analysis_plan_without_a_change(planning, first_use):
    client, engine, _ = planning
    experiment_id = _new_experiment(client)
    assert _design_edit(client, experiment_id, "factors", FACTORS).status_code == 200
    source = _read(client, experiment_id)["current"]
    outcome = _refused(
        engine,
        """
        INSERT INTO experiment_analysis_plan_revisions (
            workspace_id, experiment_id, revision, document, document_digest, convention_version_id,
            cause, first_use_operation, after_results, results_evidence, correction
        )
        SELECT workspace_id, :experiment_id, :revision, document, document_digest,
            convention_version_id, :cause, :operation, false, '{}'::jsonb, false
        FROM experiment_analysis_plan_revisions WHERE id = :id
        """,
        {
            "id": source["id"],
            "experiment_id": _new_experiment(client) if first_use else experiment_id,
            "revision": 1 if first_use else 2,
            "cause": "first_use" if first_use else "revision",
            "operation": "experiment.start" if first_use else None,
        },
    )
    assert outcome == ("23514", "chk_analysis_plan_change")
