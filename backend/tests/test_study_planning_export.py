"""Current and frozen study exports preserve typed scientific evidence."""

import csv
import io
from uuid import uuid4

import pytest
from openpyxl import load_workbook
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    AuditAction,
    AuditLog,
    ConditionAssignment,
    Experiment,
    ExperimentDesignUnit,
    ExperimentUnitBinding,
    Run,
    TargetType,
    Unit,
)
from app.services import experiment_context, experiment_export
from tests.planning_fixtures import (
    _binding_command,
    _create,
    _design_edit,
    _design_seed,
    _execution_rows,
    _transition,
    _unassign_command,
)
from tests.planning_fixtures import (
    planning as planning,
)

pytestmark = pytest.mark.integration


def test_replacement_execution_has_only_its_recorded_conditions_in_reads_and_exports(planning):
    client, engine, _ = planning
    source, factors, units = _design_seed(client)
    path = f"/api/experiments/{source}"
    unit = units[0]["id"]
    first, replacement = _execution_rows(engine, statuses=("completed", "completed"))
    cell = {"unit_id": unit, "factor_id": factors[0]["id"], "kind": "recorded"}

    bound = _binding_command(client, source, {"bindings": [{"run_id": first, "unit_id": unit}]})
    assert bound.status_code == 200, bound.text
    entered = _design_edit(
        client,
        source,
        "conditions",
        {"assignments": [{**cell, "value_numeric": "7.1", "provenance": "First run log"}]},
    )
    assert entered.status_code == 200, entered.text
    (original,) = client.get(path + "/conditions").json()["assignments"]
    unassigned = _unassign_command(client, source, first)
    assert unassigned.status_code == 200, unassigned.text
    assert client.get(path + "/conditions").json()["assignments"] == []
    for value in (
        {"value_numeric": "7.4", "provenance": "Second run log"},
        {"clear": True, "reason": "Wrong reading"},
    ):
        rejected = _design_edit(client, source, "conditions", {"assignments": [{**cell, **value}]})
        assert rejected.status_code == 409, rejected.text
        assert rejected.json() == {
            "detail": {
                "code": "design_validation_failed",
                "errors": [
                    {
                        "pointer": "/assignments/0/unit_id",
                        "code": "recorded_condition_requires_binding",
                    }
                ],
                "error_total": 1,
            }
        }
    bound = _binding_command(
        client, source, {"bindings": [{"run_id": replacement, "unit_id": unit}]}
    )
    assert bound.status_code == 200, bound.text

    assert client.get(path + "/conditions").json()["assignments"] == []
    current = client.get(path + "/matrix", params={"condition_kind": "recorded"}).json()
    assert [(row["id"], row["unit"]["conditions"]) for row in current["rows"]] == [
        (replacement, [])
    ]
    assert client.get(path + "/export").json()["context"]["conditions"] == []
    cleared = _design_edit(
        client,
        source,
        "conditions",
        {"assignments": [{**cell, "clear": True, "reason": "Wrong reading"}]},
    )
    assert cleared.status_code == 200, cleared.text

    entered = _design_edit(
        client,
        source,
        "conditions",
        {"assignments": [{**cell, "value_numeric": "7.4", "provenance": "Second run log"}]},
    )
    assert entered.status_code == 200, entered.text
    (assignment,) = client.get(path + "/conditions").json()["assignments"]
    assert assignment["binding_id"] != original["binding_id"]
    with Session(engine) as db:
        retained = db.get_one(ConditionAssignment, original["id"])
        interval = db.get_one(ExperimentUnitBinding, retained.binding_id)
        assert str(retained.value_numeric) == "7.1" and retained.superseded_at is None
        assert str(interval.run_id) == first and interval.unbound_at is not None
    exported = client.get(path + "/export", params={"format": "csv"})
    (recorded,) = [
        row for row in csv.DictReader(io.StringIO(exported.text)) if row["condition_kind"]
    ]
    assert (recorded["run_id"], recorded["binding_id"], recorded["value_numeric"]) == (
        replacement,
        assignment["binding_id"],
        "7.4",
    )
    completed = _transition(
        client,
        source,
        {
            "action": "complete",
            "conclusion": "Replacement finished",
            "acknowledge_incomplete": True,
            "reason": "Responses unavailable",
        },
    )
    assert completed.status_code == 200, completed.text
    snapshot = client.get(path + "/completion-snapshots").json()["snapshots"][0]["id"]
    frozen = client.get(path + "/export", params={"completion_snapshot_id": snapshot})
    (condition,) = frozen.json()["context"]["conditions"]
    assert (condition["binding_id"], condition["value_numeric"]) == (
        assignment["binding_id"],
        "7.4",
    )
    frozen_matrix = client.get(
        path + "/export", params={"completion_snapshot_id": snapshot, "representation": "matrix"}
    )
    assert frozen_matrix.status_code == 200, frozen_matrix.text
    (run,) = frozen_matrix.json()["matrix"]["rows"]
    (recorded,) = run["unit"]["conditions"]
    assert (run["id"], recorded["binding_id"], recorded["value_numeric"]) == (
        replacement,
        assignment["binding_id"],
        "7.4",
    )


def test_export_selection_paging_and_typed_formula_safe_csv(planning):

    client, engine, _ = planning
    source, factors, units = _design_seed(client)
    (run_id,) = _execution_rows(engine)
    bound = _binding_command(
        client, source, {"bindings": [{"run_id": run_id, "unit_id": units[0]["id"]}]}
    )
    assert bound.status_code == 200, bound.text
    assert (
        _design_edit(
            client,
            source,
            "design-units",
            {
                "units": [
                    {"id": units[0]["id"], "label": "=SUM(A1:A2)", "whole_plot_label": "Batch 1"}
                ]
            },
        ).status_code
        == 200
    )
    assigned = _design_edit(
        client,
        source,
        "conditions",
        {
            "assignments": [
                {
                    "unit_id": units[0]["id"],
                    "factor_id": factors[0]["id"],
                    "kind": "planned",
                    "value_numeric": "-7.20",
                },
                {
                    "unit_id": units[0]["id"],
                    "factor_id": factors[0]["id"],
                    "kind": "recorded",
                    "value_numeric": "-7.10",
                    "provenance": "=external()",
                },
            ]
        },
    )
    assert assigned.status_code == 200, assigned.text
    with Session(engine) as db:
        db.add_all(
            [
                ExperimentDesignUnit(
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    experiment_id=source,
                    position=index,
                    sample_role="blank",
                )
                for index in range(3, 206)
            ]
        )
        db.commit()
    page = client.get(f"/api/experiments/{source}/export")
    assert page.status_code == 200, page.text
    selection = page.json()["selection"]
    assert (
        selection["total_units"] == 205 and selection["selected_units"] == selection["limit"] == 50
    )
    assert selection["has_more"] is True and selection["mode"] == "page"
    assert len(page.json()["context"]["design_units"]) == 50
    params = {"format": "csv", "unit_ids": units[0]["id"]}
    exported = client.get(f"/api/experiments/{source}/export", params=params)
    assert exported.status_code == 200, exported.text
    rows = list(csv.DictReader(io.StringIO(exported.text)))
    assert len(rows) == 2 and {row["condition_kind"] for row in rows} == {"planned", "recorded"}
    assert {row["value_numeric"] for row in rows} == {"-7.20", "-7.10"}
    assert all(row["whole_plot_label"] == "Batch 1" for row in rows)
    matrix_url = f"/api/experiments/{source}/export?representation=matrix"
    matrix = client.get(matrix_url + "&format=csv")
    assert list(csv.DictReader(io.StringIO(matrix.text)))[1]["whole_plot_label"] == "Batch 1"
    workbook = client.get(matrix_url + "&format=xlsx")
    assert workbook.status_code == 200, workbook.text
    sheet = load_workbook(io.BytesIO(workbook.content))["Summary"]
    headers, values = sheet.values
    summary = dict(zip(headers, values, strict=True))
    assert summary["Whole plot"] == "Batch 1"
    assert summary["pH · planned"] == -7.2
    assert summary["pH · recorded"] == -7.1
    assert all(row["unit_label"] == "'=SUM(A1:A2)" for row in rows)
    assert (
        next(row for row in rows if row["condition_kind"] == "recorded")["provenance"]
        == "'=external()"
    )
    assert all(row["selection_mode"] == "explicit" and row["total_units"] == "205" for row in rows)
    assert exported.headers["Cache-Control"] == "private, no-store"
    missing = client.get(f"/api/experiments/{source}/export", params={"unit_ids": str(uuid4())})
    assert missing.status_code == 404
    assert client.get(f"/api/experiments/{source}/export?limit=201").status_code == 422
    assert (
        client.get(f"/api/experiments/{source}/export", params={**params, "offset": 1}).status_code
        == 422
    )


def test_historical_export_uses_only_frozen_names_units_and_execution_revisions(planning):

    client, engine, _ = planning
    source, factors, units = _design_seed(client)
    with Session(engine) as db:
        native = db.query(Unit).filter(Unit.base_unit_id.is_(None)).order_by(Unit.id).first()
        unit_id, old_symbol = str(native.id), native.symbol
    edited = _design_edit(
        client,
        source,
        "factors",
        {"factors": [{"id": factors[0]["id"], "unit_id": unit_id, "dimensionless": False}]},
    )
    assert edited.status_code == 200, edited.text
    assigned = _design_edit(
        client,
        source,
        "conditions",
        {
            "assignments": [
                {
                    "unit_id": units[0]["id"],
                    "factor_id": factors[0]["id"],
                    "kind": "planned",
                    "value_numeric": "1.25",
                }
            ]
        },
    )
    assert assigned.status_code == 200, assigned.text
    run = _execution_rows(engine)[0]
    assert (
        _binding_command(
            client, source, {"bindings": [{"run_id": run, "unit_id": units[0]["id"]}]}
        ).status_code
        == 200
    )
    completed = _transition(
        client,
        source,
        {
            "action": "complete",
            "conclusion": "Original conclusion",
            "acknowledge_incomplete": True,
            "reason": "Responses unavailable",
        },
    )
    assert completed.status_code == 200, completed.text
    snapshot = client.get(f"/api/experiments/{source}/completion-snapshots").json()["snapshots"][0][
        "id"
    ]
    params = {"completion_snapshot_id": snapshot, "unit_ids": units[0]["id"]}
    original = client.get(f"/api/experiments/{source}/export", params=params)
    assert original.status_code == 200, original.text
    with Session(engine) as db:
        db.get_one(Experiment, source).name = "Changed live title"
        db.get_one(Unit, unit_id).symbol = "later-symbol"
        db.get_one(Run, run).name = "Changed run"
        db.commit()
    later = client.get(f"/api/experiments/{source}/export", params=params)
    assert later.json() == original.json()
    assert later.json()["completion"]["conclusion"] == "Original conclusion"
    assert later.json()["context"]["runs"][0]["data_revision"] == "7"
    assert later.json()["context"]["catalogue_units"][0]["symbol"] == old_symbol
    current = client.get(f"/api/experiments/{source}/export", params={"unit_ids": units[0]["id"]})
    assert current.json()["context"]["experiment"]["name"] == "Changed live title"
    assert current.json()["context"]["catalogue_units"][0]["symbol"] == "later-symbol"
    hidden = _create(client, key=str(uuid4())).json()["result"]["id"]
    assert client.get(f"/api/experiments/{hidden}/export", params=params).status_code == 404


def test_matrix_export_refuses_mixed_selectors(planning, monkeypatch):
    client, engine, _ = planning
    source, _, units = _design_seed(client)
    run = _execution_rows(engine)[0]
    assert (
        _binding_command(
            client, source, {"bindings": [{"run_id": run, "unit_id": units[0]["id"]}]}
        ).status_code
        == 200
    )
    completed = _transition(
        client,
        source,
        {
            "action": "complete",
            "conclusion": "Original conclusion",
            "acknowledge_incomplete": True,
            "reason": "No responses were defined.",
        },
    )
    assert completed.status_code == 200, completed.text
    snapshot = client.get(f"/api/experiments/{source}/completion-snapshots").json()["snapshots"][0][
        "id"
    ]
    path = f"/api/experiments/{source}/export"
    for params in (
        {"representation": "matrix", "unit_ids": units[0]["id"]},
        {"representation": "matrix", "include_retired": "true"},
        {"representation": "matrix", "run_ids": [run, run]},
        {"response_ids": str(uuid4())},
        {"direction": "desc"},
    ):
        refused = client.get(path, params=params)
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"]["code"] == "invalid_export_selection"
        assert refused.headers["Cache-Control"] == "private, no-store"
    current = client.get(path, params={"representation": "matrix"})
    assert current.status_code == 200, current.text
    assert current.json()["matrix"] == client.get(f"/api/experiments/{source}/matrix").json()
    assert current.json()["source"] == {
        "kind": "current",
        "experiment_id": source,
        "record_revision": current.json()["matrix"]["record_revision"],
        "context_revision": current.json()["matrix"]["context_revision"],
        "completion_snapshot_id": None,
    }
    other = _create(client, key=str(uuid4())).json()["result"]["id"]
    foreign = client.get(
        f"/api/experiments/{other}/export",
        params={"representation": "matrix", "completion_snapshot_id": snapshot},
    )
    assert foreign.status_code == 404 and foreign.json()["detail"] == {"code": "not_found"}
    unknown = client.get(
        path, params={"representation": "matrix", "completion_snapshot_id": str(uuid4())}
    )
    assert unknown.status_code == 404 and unknown.json()["detail"] == {"code": "not_found"}
    monkeypatch.setattr(experiment_export, "MANIFEST_BYTES", 200)
    for form in ("json", "csv"):
        oversized = client.get(path, params={"representation": "matrix", "format": form})
        assert oversized.status_code == 413, oversized.text


def test_current_export_keeps_one_snapshot_during_catalogue_and_design_changes(
    planning, monkeypatch
):

    client, engine, _ = planning
    source, factors, units = _design_seed(client)
    with Session(engine) as db:
        native = db.query(Unit).filter(Unit.base_unit_id.is_(None)).order_by(Unit.id).first()
        unit_id, old_symbol = str(native.id), native.symbol
    assert (
        _design_edit(
            client,
            source,
            "factors",
            {"factors": [{"id": factors[0]["id"], "unit_id": unit_id, "dimensionless": False}]},
        ).status_code
        == 200
    )
    original = experiment_export._current_context

    def concurrent_edit(db, experiment, selected):
        with Session(engine) as writer:
            writer.get_one(Unit, unit_id).symbol = "concurrent-symbol"
            writer.get_one(ExperimentDesignUnit, units[0]["id"]).label = "Concurrent label"
            parent = writer.get_one(Experiment, source)
            parent.name = "Concurrent title"
            parent.record_revision += 1
            parent.context_revision += 1
            writer.commit()
        return original(db, experiment, selected)

    monkeypatch.setattr(experiment_export, "_current_context", concurrent_edit)
    response = client.get(f"/api/experiments/{source}/export", params={"unit_ids": units[0]["id"]})
    assert response.status_code == 200, response.text
    context = response.json()["context"]
    assert context["experiment"]["name"] == "pH screen"
    assert context["design_units"][0]["label"] == "Control"
    assert context["catalogue_units"][0]["symbol"] == old_symbol
    assert response.json()["source"]["record_revision"] == context["experiment"]["record_revision"]
    monkeypatch.setattr(experiment_export, "_current_context", original)
    refreshed = client.get(f"/api/experiments/{source}/export", params={"unit_ids": units[0]["id"]})
    assert refreshed.json()["context"]["catalogue_units"][0]["symbol"] == "concurrent-symbol"
    assert refreshed.json()["context"]["design_units"][0]["label"] == "Concurrent label"


def test_export_catalogue_chain_enforces_one_cumulative_context_budget(planning, monkeypatch):

    client, engine, _ = planning
    source, factors, _ = _design_seed(client)
    identifiers = [uuid4() for _ in range(20)]
    with Session(engine) as db:
        for index, identifier in enumerate(identifiers):
            db.add(
                Unit(
                    id=identifier,
                    symbol=f"chain-{index}",
                    name="Catalogue chain " + "x" * 80,
                    unit_type="budget-test",
                    conversion_factor_numerator=1,
                    conversion_factor_denominator=1,
                    base_unit_id=identifiers[index - 1] if 0 < index < 19 else None,
                )
            )
            db.flush()
        db.commit()
    edited = _design_edit(
        client,
        source,
        "factors",
        {
            "factors": [
                {
                    "id": factors[0]["id"],
                    "unit_id": str(identifiers[-1]),
                    "dimensionless": False,
                }
            ]
        },
    )
    assert edited.status_code == 200, edited.text
    with Session(engine) as db:
        db.get_one(Unit, identifiers[-1]).base_unit_id = identifiers[-2]
        db.commit()
    original = experiment_context._pages
    catalogue_reads = []

    def count_catalogue_reads(db, statement):
        if statement.get_final_froms()[0].name == "units":
            catalogue_reads.append(True)
        return original(db, statement)

    monkeypatch.setattr(experiment_context, "_pages", count_catalogue_reads)
    monkeypatch.setattr(experiment_context, "CONTEXT_BYTES", 5000)
    response = client.get(f"/api/experiments/{source}/export")
    assert response.status_code == 413, response.text
    assert response.json()["detail"]["code"] == "context_snapshot_too_large"
    assert 1 <= len(catalogue_reads) < len(identifiers)


def test_experiment_export_records_audit_event_only_on_success(planning):
    client, engine, actor = planning
    source, _, units = _design_seed(client)

    exported = client.get(
        f"/api/experiments/{source}/export",
        params={"format": "csv", "unit_ids": units[0]["id"]},
    )
    assert exported.status_code == 200, exported.text

    missing_id = str(uuid4())
    missing = client.get(f"/api/experiments/{missing_id}/export")
    assert missing.status_code == 404

    with Session(engine) as db:
        rows = (
            db.query(AuditLog)
            .filter(
                AuditLog.action == AuditAction.EXPORT,
                AuditLog.target_type == TargetType.EXPERIMENT.value,
            )
            .all()
        )
    assert len(rows) == 1
    row = rows[0]
    assert row.target_id == source
    assert row.workspace_id == DEVELOPMENT_SANDBOX_ID
    assert row.principal_id == actor.id
    assert row.after_json is not None
    assert row.after_json["format"] == "csv"
    assert row.after_json["representation"] == "design"
    assert row.after_json["unit_ids"] == [units[0]["id"]]
