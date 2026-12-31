"""Repeated runs keep their plans and have no evidence from the previous execution."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, select, text

from app.db.database import SessionLocal
from app.models.domain import Run, Workspace
from tests.migration_fixtures import _alembic, prepared_target
from tests.planning_fixtures import (
    _binding_command,
    _design_edit,
    _design_seed,
    _execution_rows,
    _planning_role,
)
from tests.planning_fixtures import planning as planning
from tests.unit_resolution_support import create_run, ingest_session, keyed, manual_sample

pytestmark = [pytest.mark.integration, pytest.mark.core]


@pytest.fixture
def scientist(requires_postgres):
    return {"Authorization": ingest_session("scientist")}


def test_copy_rebuilds_recipes_without_deliveries_or_samples(client, scientist):
    original = create_run("Pilot")
    manual_sample(client, scientist, original)
    path = f"/api/runs/{original}/solutions"
    stock = client.post(
        path,
        headers=keyed(scientist),
        json={
            "name": "Stock",
            "lot": "Lot A",
            "lines": [{"kind": "species", "species": "glucose", "value": 500, "unit": "g/L"}],
        },
    ).json()["result"]["id"]
    dose = {"kind": "solution", "solution_id": stock, "value": 20, "unit": "mL/L"}
    mixture = client.post(
        path, headers=keyed(scientist), json={"name": "Medium", "lines": [dose]}
    ).json()["result"]["id"]
    delivery = client.post(
        f"{path}/{mixture}/additions",
        headers=keyed(scientist),
        json={"time_hours": 4, "amount": 5, "unit": "mL"},
    )
    assert delivery.status_code == 201, delivery.text
    with SessionLocal() as db:
        run = db.get(Run, UUID(original))
        assert run is not None
        run.run_metadata = {
            "tags": ["repeat", "", None],
            "planned_metrics": None,
            "design_conditions": None,
            "medium": "   ",
            "ph": "",
            "notes": "Do not copy",
            "source_file": "results.csv",
        }
        run.description = "Previous run"
        run.run_start_ts_utc = run.created_at
        db.commit()
    preview = client.get(f"/api/runs/{original}/setup", headers=scientist).json()
    body = {"source": preview["source"], "runs": [{"name": "Repeat", **preview["setup"]["fields"]}]}
    response = client.post("/api/runs", headers=keyed(scientist), json=body)
    assert response.status_code == 201, response.text
    new = response.json()["result"]["id"]
    detail = client.get(f"/api/runs/{new}", headers=scientist).json()
    assert detail["status"] == "draft"
    assert detail["description"] is detail["run_start_ts_utc"] is detail["experiment_id"] is None
    assert detail["metadata"]["tags"] == ["repeat"]
    assert detail["metadata"]["medium"] is detail["metadata"]["ph"] is None
    assert detail["metadata"]["design_conditions"] == []
    assert not {"notes", "source_file"} & detail["metadata"].keys()
    assert not detail["has_curated_generation"]
    recipes = client.get(f"/api/runs/{new}/solutions", headers=scientist).json()["solutions"]
    medium, glucose = recipes
    assert medium["additions"] == []
    assert glucose["declaration"]["lot"] is None
    assert glucose["id"] != stock
    assert medium["declaration"]["lines"] == [{**dose, "solution_id": glucose["id"]}]
    assert not client.get(f"/api/runs/{new}/samples", headers=scientist).json()["samples"]


def test_batch_replays_once_and_keeps_template_revision(client, scientist):
    original = create_run("Source")
    preview = client.get(f"/api/runs/{original}/setup", headers=scientist).json()
    fields = {
        **preview["setup"]["fields"],
        "medium": "M9",
        "planned_feeds": "Feed A at 6 h",
        "planned_sampling_times": "4 h, 8 h",
    }
    save = {"source": preview["source"], "name": "Standard", "fields": fields}
    path = "/api/run-templates"
    saved = client.post(path, headers=keyed(scientist), json=save)
    assert saved.status_code == 201, saved.text
    template = next(
        row
        for row in client.get(path, headers=scientist).json()
        if row["source"]["id"] == saved.json()["result"]["id"]
    )
    drafts = [
        {**fields, "name": f"Standard {i + 1:02d}", "temperature_c": t}
        for i, t in enumerate([30, 33, 37])
    ]
    body = {"source": template["source"], "runs": drafts}
    headers = keyed(scientist)
    first = client.post("/api/runs", headers=headers, json=body)
    assert first.status_code == 201, first.text
    conflict = client.post("/api/runs", headers=keyed(scientist), json=body)
    assert conflict.status_code == 409
    assert all(row["name"] in conflict.json()["detail"]["message"] for row in drafts)
    assert client.get(path, headers=scientist).json()[0]["next_number"] == "4"
    copied = client.get(f"/api/runs/{first.json()['result']['id']}/setup", headers=scientist).json()
    assert copied["setup"]["fields"]["planned_sampling_times"] == "4 h, 8 h"
    assert copied["name"] == "Standard 01"
    assert copied["next_number"] == "4"
    edit = {**save, "source": template["source"], "fields": {**fields, "medium": "LB"}}
    changed = client.post(path, headers=keyed(scientist), json=edit)
    assert changed.status_code == 200, changed.text
    assert client.post("/api/runs", headers=keyed(scientist), json=body).status_code == 409
    replay = client.post("/api/runs", headers=headers, json=body)
    assert replay.json() == first.json()
    with SessionLocal() as db:
        rows = db.scalars(
            select(Run).where(Run.template_id == UUID(template["source"]["id"])).order_by(Run.name)
        ).all()
        assert [(row.run_metadata or {})["temperature_c"] for row in rows] == [30, 33, 37]
        assert all(
            (row.run_metadata or {})["medium"] == "M9"
            and (row.run_metadata or {})["template_revision"] == 1
            for row in rows
        )
        assert all((row.run_metadata or {})["planned_feeds"] == "Feed A at 6 h" for row in rows)

    delete = f"{path}/{template['source']['id']}"
    stale = client.delete(
        delete, params={"digest": template["source"]["digest"]}, headers=keyed(scientist)
    )
    assert stale.status_code == 409
    current = client.get(path, headers=scientist).json()[0]
    params = {"digest": current["source"]["digest"]}
    delete_headers = keyed(scientist)
    response = client.delete(delete, params=params, headers=delete_headers)
    assert response.status_code == 200, response.text
    assert client.delete(delete, params=params, headers=delete_headers).json() == response.json()
    assert client.delete(delete, params=params, headers=keyed(scientist)).status_code == 404
    assert client.get(path, headers=scientist).json() == []
    new = first.json()["result"]["id"]
    detail = client.get(f"/api/runs/{new}", headers=scientist).json()
    assert detail["metadata"]["template_name"] == "Standard"
    assert detail["metadata"]["template_revision"] == 1
    assert detail["metadata"]["medium"] == "M9"


def test_source_visibility_and_write_role(client, scientist):
    run_id = create_run("Original")
    preview = client.get(f"/api/runs/{run_id}/setup", headers=scientist).json()
    save = {"source": preview["source"], "name": "Trial", "fields": preview["setup"]["fields"]}
    viewer = {"Authorization": ingest_session("viewer")}
    assert client.post("/api/run-templates", headers=keyed(viewer), json=save).status_code == 403
    with SessionLocal() as db:
        other = Workspace(id=uuid4(), slug=f"other-{uuid4().hex}", name="Other")
        db.add(other)
        db.flush()
        foreign = Run(workspace_id=other.id, name="Hidden")
        db.add(foreign)
        db.flush()
        save["source"]["id"] = str(foreign.id)
        db.commit()
    refused = client.post("/api/run-templates", headers=keyed(scientist), json=save)
    assert refused.status_code == 404
    assert refused.json()["detail"]["code"] == "not_found"


def test_design_preview_excludes_recorded_factors_and_execution(planning):
    client, engine, _ = planning
    experiment, factors, units = _design_seed(client)
    run_id = _execution_rows(engine)[0]
    binding = {"run_id": run_id, "unit_id": units[0]["id"]}
    assert _binding_command(client, experiment, {"bindings": [binding]}).is_success
    factor = {"unit_id": units[0]["id"], "factor_id": factors[0]["id"]}
    assignments = [
        {**factor, "kind": "planned", "value_numeric": "7.2"},
        {**factor, "kind": "recorded", "value_numeric": "7.1", "provenance": "Logbook"},
    ]
    assert _design_edit(client, experiment, "conditions", {"assignments": assignments}).is_success
    preview = client.get(f"/api/runs/{run_id}/setup").json()
    assert preview["setup"]["design_conditions"] == ["pH = 7.2"]
    body = {"source": preview["source"], "runs": [{"name": "Next", **preview["setup"]["fields"]}]}
    new = client.post("/api/runs", headers=keyed({}), json=body).json()["result"]["id"]
    assert client.get(f"/api/runs/{new}").json()["experiment_id"] is None
    assert client.get(f"/api/runs/{new}/events").json()["events"] == []


def test_reference_audit_history_survives_template_migration_in_both_directions(guarded_database):
    revision = "run_templates_20261231"
    target = prepared_target(guarded_database, "template_audit", revision)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as db:
            db.execute(
                text(
                    "INSERT INTO audit_logs (actor, action, target_type) "
                    "VALUES ('Scientist', 'create', 'reference_set')"
                )
            )
        for command, destination in (("downgrade", "-1"), ("upgrade", revision)):
            moved = _alembic(target, command, destination)
            assert moved.returncode == 0, moved.stderr
            with engine.connect() as db:
                assert (
                    db.scalar(
                        text("SELECT count(*) FROM audit_logs WHERE target_type = 'reference_set'")
                    )
                    == 1
                )
    finally:
        engine.dispose()


def test_follow_ups_bind_and_copy_plans_in_one_replayable_change(planning):
    client, engine, _ = planning
    experiment, factors, units = _design_seed(client)
    path = f"/api/experiments/{experiment}"
    planned = {
        "unit_id": units[0]["id"],
        "factor_id": factors[0]["id"],
        "kind": "planned",
        "value_numeric": "7",
    }
    assert _design_edit(client, experiment, "conditions", {"assignments": [planned]}).is_success
    assert _design_edit(
        client,
        experiment,
        "design-units",
        {
            "units": [
                {
                    "id": units[0]["id"],
                    "replicate_kind": "grouped",
                    "replicate_group": "Series A",
                    "design_role": "center_point",
                },
            ]
        },
    ).is_success
    revision = client.get(path).json()["record_revision"]
    first, second = _execution_rows(engine, statuses=("completed", "completed"))
    source = client.get(f"/api/runs/{first}/setup").json()
    other = client.get(f"/api/runs/{second}/setup").json()
    target = {"unit_id": units[0]["id"], "vessel_id": None}
    body = {
        "experiment": {"id": experiment, "record_revision": revision},
        "source": source["source"],
        "runs": [
            {**source["setup"]["fields"], "name": "Batch A", "assignment": target},
            {
                **other["setup"]["fields"],
                "name": "Batch B",
                "ph": 7.2,
                "assignment": {
                    **target,
                    "copy_label": "Repeat",
                    "source": other["source"],
                    "values": [{**planned, "value_numeric": "7.2"}],
                },
            },
        ],
    }
    headers = keyed({})
    result = client.post("/api/runs", headers=headers, json=body)
    assert result.status_code == 201, result.text
    assert client.post("/api/runs", headers=headers, json=body).json() == result.json()
    assert client.post("/api/runs", headers=keyed({}), json=body).status_code == 412
    a, b = result.json()["run_ids"]
    assert client.get(path).json()["status"] == "active"
    bound = client.get(f"{path}/design-units").json()["units"]
    assert [(unit["label"], unit["current_run_id"]) for unit in bound] == [
        ("Control", a),
        ("Treatment", None),
        ("Repeat", b),
    ]
    assert bound[0]["replicate_group"] == "Series A"
    assert bound[2]["replicate_group"] is None
    assert bound[2]["replicate_kind"] == bound[2]["design_role"] == "unspecified"
    assert client.get(f"/api/runs/{a}/setup").json()["setup"]["design_conditions"] == ["pH = 7"]
    assert client.get(f"/api/runs/{b}/setup").json()["setup"]["design_conditions"] == ["pH = 7.2"]
    assert client.get(f"/api/runs/{first}/setup").json() == source


def test_follow_up_drops_old_medium_and_validation_role(planning):
    client, engine, actor = planning
    experiment, _, units = _design_seed(client)
    unit = units[1]["id"]
    assert _design_edit(
        client, experiment, "design-units", {"units": [{"id": unit, "design_role": "validation"}]}
    ).is_success
    run = _execution_rows(engine)[0]
    for name in ("Medium", "Feed"):
        response = client.post(
            f"/api/runs/{run}/solutions", headers=keyed({}), json={"name": name, "lines": []}
        )
        assert response.is_success, response.text
    source = client.get(f"/api/runs/{run}/setup").json()
    path = f"/api/experiments/{experiment}"
    body = {
        "source": source["source"],
        "experiment": {
            "id": experiment,
            "record_revision": client.get(path).json()["record_revision"],
        },
        "runs": [
            {
                **source["setup"]["fields"],
                "name": "Fresh",
                "medium": "M9",
                "assignment": {"unit_id": unit, "copy_label": "New", "vessel_id": None},
            }
        ],
    }
    response = client.post("/api/runs", headers=keyed({}), json=body)
    assert response.is_success, response.text
    draft = response.json()["result"]["id"]
    solutions = client.get(f"/api/runs/{draft}/solutions").json()["solutions"]
    assert [row["declaration"]["name"] for row in solutions] == ["Feed"]
    assert client.get(path + "/design-units").json()["units"][-1]["design_role"] == "unspecified"
    _planning_role(engine, actor, "viewer")
    assert client.post("/api/runs", headers=keyed({}), json=body).status_code == 403


def test_late_factor_refusal_rolls_back_drafts_and_bindings(planning):
    client, _, _ = planning
    experiment, factors, units = _design_seed(client)
    path = f"/api/experiments/{experiment}"
    before = client.get(path).json()
    target = {"unit_id": units[1]["id"], "vessel_id": None}
    invalid = {
        "unit_id": units[1]["id"],
        "factor_id": factors[1]["id"],
        "kind": "planned",
        "value_categorical": "C",
    }
    fields = {
        "ph": 7,
        "strain": None,
        "medium": None,
        "temperature_c": 34,
        "agitation_rpm": None,
        "tags": [],
        "planned_feeds": None,
    }
    body = {
        "source": None,
        "experiment": {"id": experiment, "record_revision": before["record_revision"]},
        "runs": [
            {**fields, "name": "Next A", "assignment": target},
            {
                **fields,
                "name": "Next B",
                "assignment": {**target, "copy_label": "Copy", "values": [invalid]},
            },
        ],
    }
    response = client.post("/api/runs", headers=keyed({}), json=body)
    assert response.status_code == 422, response.text
    assert "undeclared_level" in response.text
    assert client.get(path).json() == before
    assert client.get("/api/runs", params={"search": "Next"}).json()["runs"] == []
