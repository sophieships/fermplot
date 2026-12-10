"""Treatment membership and labels from current experiment design records."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import COMPANY_HISTORY_ID, DEVELOPMENT_SANDBOX_ID
from app.kernel.refusals import NotVisible, Refusal
from app.models.domain import Experiment, Run, Unit
from app.services.experiment_treatments import resolve_treatments
from scripts.synth_data.studies.definitions import ECOLI_INDUCTION_DOE, PICHIA_METHANOL
from tests.delegated_fixtures import STUDY, VIEWER, _bearer, _mint, _signed_in
from tests.delegated_fixtures import delegated as delegated
from tests.planning_fixtures import (
    _binding_command,
    _create,
    _design_edit,
    _design_seed,
    _execution_rows,
    _unassign_command,
)
from tests.planning_fixtures import planning as planning

pytestmark = [pytest.mark.integration, pytest.mark.core]


def _bind(client, experiment_id, units, run_ids):
    response = _binding_command(
        client,
        experiment_id,
        {
            "bindings": [
                {"unit_id": unit["id"], "run_id": run_id}
                for unit, run_id in zip(units, run_ids, strict=True)
            ]
        },
    )
    assert response.status_code == 200, response.text


@pytest.fixture
def corpus_design(planning, request):
    client, engine, _ = planning
    spec = request.param
    experiment = _create(client, name=spec.name).json()["result"]["id"]
    with Session(engine) as db:
        symbols = {
            symbol: str(unit_id) for symbol, unit_id in db.execute(select(Unit.symbol, Unit.id))
        }
    factors = _design_edit(
        client,
        experiment,
        "factors",
        {
            "factors": [
                {
                    "name": factor.name,
                    "kind": factor.kind,
                    "position": position,
                    "unit_id": symbols[factor.unit],
                }
                for position, factor in enumerate(spec.factors, 1)
            ]
        },
    )
    assert factors.status_code == 200, factors.text
    factor_rows = client.get(f"/api/experiments/{experiment}/factors").json()["factors"]
    planned = spec.executed_units()
    units = _design_edit(
        client,
        experiment,
        "design-units",
        {
            "units": [
                {
                    "label": unit.label,
                    "position": position,
                    "sample_role": unit.sample_role,
                    "block_label": unit.block_label,
                    "replicate_kind": unit.replicate_kind,
                    "replicate_group": unit.replicate_group,
                }
                for position, unit in enumerate(planned, 1)
            ]
        },
    )
    assert units.status_code == 200, units.text
    unit_rows = client.get(f"/api/experiments/{experiment}/design-units").json()["units"]
    assignments = _design_edit(
        client,
        experiment,
        "conditions",
        {
            "assignments": [
                {
                    "unit_id": row["id"],
                    "factor_id": factor["id"],
                    "kind": "planned",
                    "value_numeric": str(unit.planned[factor["name"]]),
                }
                for row, unit in zip(unit_rows, planned, strict=True)
                for factor in factor_rows
            ]
        },
    )
    assert assignments.status_code == 200, assignments.text
    run_ids = _execution_rows(engine, statuses=("completed",) * len(planned))
    _bind(client, experiment, unit_rows, run_ids)
    return experiment, run_ids


@pytest.mark.parametrize("corpus_design", [PICHIA_METHANOL], indirect=True)
def test_fp510_pools_three_blocks_and_pages_whole_treatments(planning, corpus_design):
    client, engine, _ = planning
    experiment, run_ids = corpus_design
    path = f"/api/experiments/{experiment}/treatments"
    first = client.get(path, params={"limit": 2})
    second = client.get(path, params={"limit": 2, "offset": 2})
    assert first.status_code == second.status_code == 200
    assert first.headers["Cache-Control"] == "private, no-store"
    pages = [first.json(), second.json()]
    assert [(page["total"], page["limit"], page["offset"]) for page in pages] == [
        (4, 2, 0),
        (4, 2, 2),
    ]
    entries = [entry for page in pages for entry in page["treatments"]]
    assert {entry["label"]: len(entry["run_ids"]) for entry in entries} == {
        "Methanol setpoint 0.5 g/L": 3,
        "Methanol setpoint 1.5 g/L": 3,
        "Methanol setpoint 3 g/L": 3,
        "Methanol setpoint 5 g/L": 3,
    }
    assert len({entry["id"] for entry in entries}) == 4
    assert sorted(run_id for entry in entries for run_id in entry["run_ids"]) == sorted(run_ids)
    assert client.get(path).json()["treatments"] == entries
    assert client.get(path, params={"offset": 4}).json()["treatments"] == []

    [first_entry] = [entry for entry in entries if run_ids[0] in entry["run_ids"]]
    assert first_entry["run_ids"][0] == run_ids[0]
    first_run = UUID(run_ids[0])
    with Session(engine) as db:
        [selected] = resolve_treatments(
            db, UUID(experiment), [first_run, first_run], workspace_id=DEVELOPMENT_SANDBOX_ID
        )
    assert selected.id == first_entry["id"]
    assert selected.run_ids == [first_run]


@pytest.mark.parametrize("corpus_design", [ECOLI_INDUCTION_DOE], indirect=True)
def test_fp101_returns_all_28_runs_in_nine_treatments(planning, corpus_design):
    client, _, _ = planning
    experiment, run_ids = corpus_design
    response = client.get(f"/api/experiments/{experiment}/treatments")
    assert response.status_code == 200, response.text
    entries = response.json()["treatments"]
    assert {
        tuple(factor["value_numeric"] for factor in entry["factor_values"]): len(entry["run_ids"])
        for entry in entries
    } == {
        ("25", "0.1"): 4,
        ("25", "0.5"): 2,
        ("25", "1"): 4,
        ("30", "0.1"): 2,
        ("30", "0.5"): 4,
        ("30", "1"): 2,
        ("37", "0.1"): 4,
        ("37", "0.5"): 2,
        ("37", "1"): 4,
    }
    assert sorted(run_id for entry in entries for run_id in entry["run_ids"]) == sorted(run_ids)
    [center] = [
        entry for entry in entries if entry["label"] == "Induction temperature 30 C · IPTG 0.5 mM"
    ]
    assert [factor["unit_symbol"] for factor in center["factor_values"]] == ["C", "mM"]


def test_current_planned_values_pool_equal_decimals_and_exclude_recorded_values(planning):
    client, engine, _ = planning
    experiment, (ph, feed), units = _design_seed(client)
    run_ids = _execution_rows(engine, statuses=("completed", "completed"))
    _bind(client, experiment, units, run_ids)
    assignments = [
        dict(unit_id=unit["id"], factor_id=ph["id"], kind="planned", value_numeric=value)
        for unit, value in zip(units, ("1.5", "2.0"), strict=True)
    ] + [
        dict(unit_id=unit["id"], factor_id=feed["id"], kind="planned", value_categorical="A")
        for unit in units
    ]
    response = _design_edit(client, experiment, "conditions", {"assignments": assignments})
    assert response.status_code == 200, response.text
    path = f"/api/experiments/{experiment}/treatments"
    assert client.get(path).json()["total"] == 2

    response = _design_edit(
        client,
        experiment,
        "conditions",
        {
            "assignments": [
                {**assignments[1], "value_numeric": "1.50"},
                {**assignments[1], "kind": "recorded", "value_numeric": "3", "provenance": "Log"},
            ]
        },
    )
    assert response.status_code == 200, response.text
    [entry] = client.get(path).json()["treatments"]
    assert entry["kind"] == "planned"
    assert entry["label"] == "pH 1.5 · Feed A"
    assert entry["run_ids"] == run_ids


def test_equal_assignments_pool_after_a_factor_edit(planning):
    client, engine, _ = planning
    experiment, (ph, feed), units = _design_seed(client)
    run_ids = _execution_rows(engine, statuses=("completed",) * 3)

    assignments = [
        {"factor_id": ph["id"], "kind": "planned", "value_numeric": "7"},
        {"factor_id": feed["id"], "kind": "planned", "value_categorical": "A"},
    ]
    initial = _design_edit(
        client,
        experiment,
        "conditions",
        {
            "assignments": [
                dict(value, unit_id=unit["id"]) for unit in units for value in assignments
            ]
        },
    )
    assert initial.status_code == 200, initial.text
    _bind(client, experiment, units, run_ids[:2])
    path = f"/api/experiments/{experiment}/treatments"
    [before] = client.get(path).json()["treatments"]
    assert before["label"] == "pH 7 · Feed A"

    edited = _design_edit(
        client,
        experiment,
        "factors",
        {"factors": [{"id": feed["id"], "name": "Feed strategy", "levels": ["A", "B", "C"]}]},
    )
    assert edited.status_code == 200, edited.text
    authored = _design_edit(
        client,
        experiment,
        "design-units",
        {"units": [{"position": 3, "sample_role": "treatment"}]},
    )
    assert authored.status_code == 200, authored.text
    third_unit = client.get(f"/api/experiments/{experiment}/design-units").json()["units"][2]
    assigned = _design_edit(
        client,
        experiment,
        "conditions",
        {"assignments": [dict(value, unit_id=third_unit["id"]) for value in assignments]},
    )
    assert assigned.status_code == 200, assigned.text
    _bind(client, experiment, [third_unit], run_ids[2:])

    [entry] = client.get(path).json()["treatments"]
    assert entry["label"] == "pH 7 · Feed strategy A"
    assert entry["run_ids"] == run_ids
    assert entry["id"] == before["id"]


def test_reordering_factors_keeps_treatment_ids(planning):
    client, engine, _ = planning
    experiment, (ph, feed), units = _design_seed(client)
    run_ids = _execution_rows(engine, statuses=("completed", "completed"))
    assigned = _design_edit(
        client,
        experiment,
        "conditions",
        {
            "assignments": [
                {
                    "unit_id": unit["id"],
                    "factor_id": ph["id"],
                    "kind": "planned",
                    "value_numeric": value,
                }
                for unit, value in zip(units, ("7", "8"), strict=True)
            ]
            + [
                {
                    "unit_id": unit["id"],
                    "factor_id": feed["id"],
                    "kind": "planned",
                    "value_categorical": "A",
                }
                for unit in units
            ]
        },
    )
    assert assigned.status_code == 200, assigned.text
    _bind(client, experiment, units, run_ids)
    path = f"/api/experiments/{experiment}/treatments"
    before = client.get(path).json()["treatments"]
    assert [entry["label"] for entry in before] == ["pH 7 · Feed A", "pH 8 · Feed A"]

    edited = _design_edit(
        client,
        experiment,
        "factors",
        {"factors": [{"id": ph["id"], "position": 2}, {"id": feed["id"], "position": 1}]},
    )
    assert edited.status_code == 200, edited.text
    after = client.get(path).json()["treatments"]
    assert [entry["label"] for entry in after] == ["Feed A · pH 7", "Feed A · pH 8"]
    assert [entry["id"] for entry in after] == [entry["id"] for entry in before]


def test_unpooled_runs_keep_their_names_reasons_and_available_planned_values(planning):
    client, engine, _ = planning
    experiment, (ph, _), units = _design_seed(client)
    authored = _design_edit(
        client,
        experiment,
        "design-units",
        {"units": [{"position": 3, "sample_role": "treatment"}]},
    )
    assert authored.status_code == 200, authored.text
    units = client.get(f"/api/experiments/{experiment}/design-units").json()["units"]
    incomplete, retired, empty = _execution_rows(engine, statuses=("completed",) * 3)
    _bind(client, experiment, units, [incomplete, retired, empty])
    response = _design_edit(
        client,
        experiment,
        "conditions",
        {
            "assignments": [
                dict(unit_id=unit["id"], factor_id=ph["id"], kind="planned", value_numeric="7")
                for unit in units[:2]
            ]
        },
    )
    assert response.status_code == 200, response.text
    assert _unassign_command(client, experiment, retired).status_code == 200
    retired_unit = _design_edit(
        client,
        experiment,
        "design-units",
        {
            "units": [
                {"id": units[1]["id"], "retire": True},
            ]
        },
    )
    assert retired_unit.status_code == 200, retired_unit.text
    (unbound,) = _execution_rows(engine, experiment_id=experiment)
    with Session(engine) as db, db.begin():
        db.execute(update(Run).where(Run.id == retired).values(experiment_id=experiment))

    response = client.get(f"/api/experiments/{experiment}/treatments")
    assert response.status_code == 200, response.text
    assert {
        tuple(entry["run_ids"]): (
            entry["label"],
            entry["kind"],
            [value["value_numeric"] for value in entry["factor_values"]],
        )
        for entry in response.json()["treatments"]
    } == {
        (incomplete,): ("Execution 0", "incomplete_planned_values", ["7"]),
        (retired,): ("Execution 1", "retired_unit", ["7"]),
        (empty,): ("Execution 2", "incomplete_planned_values", []),
        (unbound,): ("Execution 0", "no_binding", []),
    }


def test_a_current_reference_with_another_home_can_be_selected(planning):
    client, engine, _ = planning
    created = _create(client)
    experiment = created.json()["result"]["id"]
    other = _create(client, key="other-home").json()["result"]["id"]
    reference, unrelated = _execution_rows(
        engine, statuses=("completed", "completed"), experiment_id=other
    )
    reference_post = client.post(
        f"/api/experiments/{experiment}/reference-runs",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": created.headers["ETag"]},
        json={"run_id": reference, "label": "Reference label", "position": 1},
    )
    assert reference_post.status_code == 200, reference_post.text

    response = client.get(f"/api/experiments/{experiment}/treatments")
    assert response.status_code == 200, response.text
    [entry] = response.json()["treatments"]
    assert entry["kind"] == "reference_run"
    assert entry["run_ids"] == [reference]
    assert entry["label"] == "Execution 0"

    with Session(engine) as db:
        [selected] = resolve_treatments(
            db, UUID(experiment), [UUID(reference)], workspace_id=DEVELOPMENT_SANDBOX_ID
        )
        assert selected.model_dump(mode="json") == entry
        with pytest.raises(Refusal) as outside:
            resolve_treatments(
                db, UUID(experiment), [UUID(unrelated)], workspace_id=DEVELOPMENT_SANDBOX_ID
            )
        assert outside.value.status == 422
        assert outside.value.detail == {
            "code": "comparison_treatment_experiments",
            "message": "Each run must be a home or current reference run of the experiment.",
        }
        with pytest.raises(NotVisible):
            resolve_treatments(db, UUID(experiment), [uuid4()], workspace_id=DEVELOPMENT_SANDBOX_ID)


def test_treatments_allow_viewers_and_require_the_delegated_read_scope(delegated):
    client, engine = delegated
    foreign = uuid4()
    with Session(engine) as db, db.begin():
        db.add(Experiment(id=foreign, workspace_id=COMPANY_HISTORY_ID, name="Outside workspace"))
    path = f"/api/experiments/{STUDY}/treatments"
    read_secret, _ = _mint(client, scopes=["experiments:read"])
    data_secret, _ = _mint(client, scopes=["data:read"])
    read = client.get(path, headers=_bearer(read_secret))
    assert read.status_code == 200
    assert read.json()["treatments"] == []
    denied = client.get(path, headers=_bearer(data_secret))
    assert (denied.status_code, denied.json()) == (
        403,
        {"detail": {"code": "delegated_scope_denied"}},
    )
    foreign_path = f"/api/experiments/{foreign}/treatments"
    with _signed_in(VIEWER) as viewer:
        assert (
            viewer.get(path, headers={"X-Workspace-ID": str(DEVELOPMENT_SANDBOX_ID)}).status_code
            == 200
        )
        hidden = viewer.get(foreign_path, headers={"X-Workspace-ID": str(DEVELOPMENT_SANDBOX_ID)})
    assert (hidden.status_code, hidden.json()) == (404, {"detail": {"code": "not_found"}})
