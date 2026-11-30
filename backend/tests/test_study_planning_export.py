"""Current and frozen study exports preserve typed scientific evidence."""

import csv
import io
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import Experiment, ExperimentDesignUnit, Run, Unit
from app.services import experiment_context, experiment_export
from tests.planning_fixtures import (
    _binding_command,
    _create,
    _design_edit,
    _design_seed,
    _execution_rows,
    _transition,
)
from tests.planning_fixtures import (
    planning as planning,
)

pytestmark = pytest.mark.integration


def test_export_selection_paging_and_typed_formula_safe_csv(planning):

    client, engine, _ = planning
    source, factors, units = _design_seed(client)
    assert (
        _design_edit(
            client,
            source,
            "design-units",
            {"units": [{"id": units[0]["id"], "label": "=SUM(A1:A2)"}]},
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
        db.get(Experiment, source).name = "Changed live title"
        db.get(Unit, unit_id).symbol = "later-symbol"
        db.get(Run, run).name = "Changed run"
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


def test_matrix_export_refuses_mixed_selectors_and_original_unavailable_milestones(
    planning, monkeypatch
):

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
            "reason": "Responses unavailable",
        },
    )
    assert completed.status_code == 200, completed.text
    snapshot = client.get(f"/api/experiments/{source}/completion-snapshots").json()["snapshots"][0][
        "id"
    ]
    path = f"/api/experiments/{source}/export"
    unavailable = client.get(
        path, params={"representation": "matrix", "completion_snapshot_id": snapshot}
    )
    assert unavailable.status_code == 409, unavailable.text
    assert unavailable.json()["detail"]["code"] == "completion_responses_unavailable"
    assert unavailable.headers["Cache-Control"] == "private, no-store"
    design = client.get(path, params={"completion_snapshot_id": snapshot})
    assert design.status_code == 200, design.text
    assert design.json()["response_manifest"]["availability"] == "responses_unavailable"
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
            writer.get(Unit, unit_id).symbol = "concurrent-symbol"
            writer.get(ExperimentDesignUnit, units[0]["id"]).label = "Concurrent label"
            parent = writer.get(Experiment, source)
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
        db.get(Unit, identifiers[-1]).base_unit_id = identifiers[-2]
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
