"""Factor coding revisions, refusals, and retained lineage."""

from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.core.digests import ARTIFACT_V1, canonical_digest
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import Experiment, FactorDefinition
from tests.migration_fixtures import _refused
from tests.planning_fixtures import (
    _binding_command,
    _design_edit,
    _design_seed,
    _duplicate_command,
    _execution_rows,
)
from tests.planning_fixtures import planning as planning
from tests.test_analysis_plans_api import (
    EMPTY,
    FACTORS,
    _foreign_experiment,
    _new_experiment,
    _read,
    _revise,
)

pytestmark = pytest.mark.integration


def test_factor_codings_are_canonical_and_duplicate_with_new_factor_ids(planning):
    client, _, _ = planning
    experiment, factors, units = _design_seed(client)
    before = _read(client, experiment)["current"]
    numeric, categorical = factors
    planned = _design_edit(
        client,
        experiment,
        "conditions",
        {
            "assignments": [
                {
                    "unit_id": unit["id"],
                    "factor_id": numeric["id"],
                    "kind": "planned",
                    "value_numeric": value,
                }
                for unit, value in zip(units, ("2.0", "5"), strict=True)
            ],
        },
    )
    assert planned.status_code == 200, planned.text
    codings = sorted(
        [
            {"factor_id": numeric["id"], "coding": "number"},
            {"factor_id": categorical["id"], "coding": "categories"},
        ],
        key=lambda item: item["factor_id"],
    )
    result = _revise(client, experiment, {**EMPTY, "factor_codings": codings[::-1]})
    assert result.status_code == 200, result.text
    read = _read(client, experiment)
    current = read["current"]
    assert current["document"] == {**EMPTY, "factor_codings": codings}
    assert current["document_digest"] == canonical_digest(current["document"], ARTIFACT_V1)
    assert current["document_digest"] != before["document_digest"]
    assert current["changed_fields"] == [
        {"path": "/document/factor_codings", "before": None, "after": codings}
    ]
    assert _revise(client, experiment, current["document"]).status_code == 200
    assert _read(client, experiment) == read

    duplicate = _duplicate_command(
        client, experiment, {"name": "Follow-up", "experiment_type": "optimization"}
    )
    assert duplicate.status_code == 201, duplicate.text
    duplicate_id = duplicate.json()["result"]["id"]
    new_factors = client.get(f"/api/experiments/{duplicate_id}/factors").json()["factors"]
    clone = _read(client, duplicate_id)["current"]
    assert {item["factor_id"]: item["coding"] for item in clone["document"]["factor_codings"]} == {
        new_factors[0]["id"]: "number",
        new_factors[1]["id"]: "categories",
    }

    assert _revise(client, experiment, {**EMPTY, "factor_codings": []}).status_code == 200
    cleared = _read(client, experiment, limit=1, offset=1)
    assert cleared["current"]["document"] == EMPTY
    assert cleared["current"]["document_digest"] == before["document_digest"]
    assert cleared["current"]["changed_fields"] == [
        {"path": "/document/factor_codings", "before": codings, "after": None}
    ]
    assert cleared["revisions"] == [current]


def test_invalid_number_codings_explain_which_factor_and_why(planning):
    client, _, _ = planning
    experiment, (numeric, categorical), units = _design_seed(client)
    for path, content in (
        ("design-units", {"units": [{"id": units[1]["id"], "design_role": "center_point"}]}),
        (
            "conditions",
            {
                "assignments": [
                    {
                        "factor_id": numeric["id"],
                        "unit_id": unit["id"],
                        "kind": "planned",
                        "value_numeric": value,
                    }
                    for unit, value in zip(units, ("2", "3"), strict=True)
                ]
            },
        ),
    ):
        result = _design_edit(client, experiment, path, content)
        assert result.status_code == 200, result.text
    text_levels = _design_edit(
        client,
        experiment,
        "conditions",
        {
            "assignments": [
                {
                    "factor_id": categorical["id"],
                    "unit_id": unit["id"],
                    "kind": "planned",
                    "value_categorical": value,
                }
                for unit, value in zip(units, ("A", "B"), strict=True)
            ],
        },
    )
    assert text_levels.status_code == 200, text_levels.text
    for factor, why in (
        (categorical, "declared numeric"),
        (numeric, "two distinct non-centre levels"),
    ):
        refused = _revise(
            client,
            experiment,
            {**EMPTY, "factor_codings": [{"factor_id": factor["id"], "coding": "number"}]},
        )
        assert refused.status_code == 422, refused.text
        detail = refused.json()["detail"]
        assert detail["factor_id"] == factor["id"]
        assert factor["name"] in detail["message"] and why in detail["message"]

    repeated = [{"factor_id": numeric["id"], "coding": "categories"}] * 2
    refused = _revise(client, experiment, {**EMPTY, "factor_codings": repeated})
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["code"] == "analysis_plan_duplicate_factor_coding"
    assert _read(client, experiment)["current"]["document"] == EMPTY


def _foreign_factor_ids(client, engine):
    other = _new_experiment(client)
    edited = _design_edit(client, other, "factors", FACTORS)
    assert edited.status_code == 200, edited.text
    [foreign] = client.get(f"/api/experiments/{other}/factors").json()["factors"]
    outside = _foreign_experiment(engine)
    outside_factor = uuid4()
    with Session(engine) as db:
        study = db.get_one(Experiment, outside)
        db.add(
            FactorDefinition(
                id=outside_factor,
                workspace_id=study.workspace_id,
                experiment_id=outside,
                name="Foreign factor",
                kind="numeric",
                position=1,
            )
        )
        db.commit()
    return foreign["id"], str(outside_factor)


def test_factor_codings_refuse_foreign_factors_and_protect_the_revision(planning):
    client, engine, _ = planning
    experiment, (own, spare), _ = _design_seed(client)
    foreign, outside = _foreign_factor_ids(client, engine)
    for factor_id in (foreign, outside):
        refused = _revise(
            client,
            experiment,
            {**EMPTY, "factor_codings": [{"factor_id": factor_id, "coding": "categories"}]},
        )
        assert refused.status_code == 404, refused.text
        assert refused.json()["detail"] == {"code": "not_found"}
    saved = _revise(
        client,
        experiment,
        {**EMPTY, "factor_codings": [{"factor_id": own["id"], "coding": "categories"}]},
    )
    assert saved.status_code == 200, saved.text
    current = _read(client, experiment)["current"]
    insert = """
        INSERT INTO experiment_analysis_plan_factor_codings
            (plan_revision_id, factor_id, experiment_id, workspace_id, coding)
        VALUES (:revision, :factor, :experiment, :workspace, 'categories')
    """
    scope = {"experiment": experiment, "workspace": DEVELOPMENT_SANDBOX_ID}
    assert _refused(engine, insert, {**scope, "revision": uuid4(), "factor": foreign})[0] == "23503"
    assert (
        _refused(engine, insert, {**scope, "revision": current["id"], "factor": spare["id"]})[0]
        == "23514"
    )
    for statement in (
        "UPDATE experiment_analysis_plan_factor_codings SET coding = 'number' WHERE plan_revision_id = :revision",
        "DELETE FROM experiment_analysis_plan_factor_codings WHERE plan_revision_id = :revision",
    ):
        assert _refused(engine, statement, {"revision": current["id"]})[0] == "23514"
    assert _read(client, experiment)["current"] == current


def test_a_center_point_entered_before_any_corner_leaves_the_plan_readable(planning):
    client, engine, _ = planning
    experiment = _new_experiment(client)

    def edit(path, body):
        result = _design_edit(client, experiment, path, body)
        assert result.status_code == 200, result.text

    edit(
        "factors",
        {
            "factors": [
                {"name": name, "kind": "numeric", "dimensionless": True, "position": position}
                for position, name in enumerate(("Dose", "Feed"), start=1)
            ]
        },
    )
    edit(
        "design-units",
        {
            "units": [
                {
                    "sample_role": "treatment",
                    "design_role": "center_point" if position == 1 else "factorial",
                    "replicate_kind": "independent",
                    "position": position,
                }
                for position in range(1, 6)
            ]
        },
    )
    factors = client.get(f"/api/experiments/{experiment}/factors").json()["factors"]
    units = client.get(f"/api/experiments/{experiment}/design-units").json()["units"]

    def assign(rows):
        edit(
            "conditions",
            {
                "assignments": [
                    {
                        "unit_id": unit["id"],
                        "factor_id": factor["id"],
                        "kind": "planned",
                        "value_numeric": level,
                    }
                    for unit, levels in rows
                    for factor, level in zip(factors, levels, strict=True)
                ]
            },
        )

    runs = _execution_rows(engine, statuses=("completed",) * len(units))
    bound = _binding_command(
        client,
        experiment,
        {
            "bindings": [
                {"run_id": run, "unit_id": unit["id"]}
                for run, unit in zip(runs, units, strict=True)
            ]
        },
    )
    assert bound.status_code == 200, bound.text

    center, *corners = units
    assign([(center, ("30", "2"))])
    partial = _read(client, experiment)
    assert partial["effects_model_suggestion"] is None
    assert [item["coding"] for item in partial["effects_factor_coding_suggestions"]] == [None, None]

    levels = [("20", "1"), ("20", "3"), ("40", "1"), ("40", "3")]
    assign(list(zip(corners, levels, strict=True)))
    complete = _read(client, experiment)
    assert complete["effects_model_suggestion"]["model"] == "two_factor_interactions"
    assert [item["coding"] for item in complete["effects_factor_coding_suggestions"]] == [
        "number",
        "number",
    ]
