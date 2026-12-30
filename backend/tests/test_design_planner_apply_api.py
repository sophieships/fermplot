"""A reviewed sheet and the previous Effects outcomes share a single experiment change."""

import pytest
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType
from tests.analysis_plan_fixtures import refresh_effects_values, set_retained_peak
from tests.analysis_plan_fixtures import study as study
from tests.migration_fixtures import _refused
from tests.planning_fixtures import (
    _counts,
    _design_edit,
    _mixed_preview,
    _planner_experiment,
    _planner_preview,
    _planner_request,
)
from tests.planning_fixtures import planning as planning
from tests.retained_execution_fixtures import attach_retained_source, retained_run
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.test_analysis_plans_api import _read
from tests.test_design_planner_repair_api import _screen
from tests.test_effects_captures_api import _assert_payload, _capture_path
from tests.test_experiment_confirmations import _commit, _history, _review

pytestmark = pytest.mark.integration
HISTORY = "/design-proposals/history"


@pytest.mark.parametrize("study", ["screening"], indirect=True)
def test_adoption_explains_and_preserves_the_model_changes_it_makes(study):
    client, experiment = study.client, study.experiment_id
    request = _planner_request(client, experiment, capacity=10)
    dose, feed = [axis["factor_id"] for axis in request["factors"]]
    document = {
        "schema_version": 1,
        "effects_model": "main_effects",
        "model_factor_ids": [dose],
        "factor_codings": [{"factor_id": dose, "coding": "categories"}],
    }
    study.write("PUT", "/analysis-plan", {"document": document, "reason": "Compare dose levels"})
    before = _read(client, experiment)["current"]
    preview = client.post(study.root + "/design-proposals/preview", json=request).json()
    warnings = preview["warnings"]
    assert any("Adoption" in w and "numeric" in w and "Dose" in w for w in warnings)
    assert any("all active factors" in w and "Feed" in w for w in warnings)
    assert _read(client, experiment)["current"] == before
    path, headers, body, _ = _planner_preview(client, experiment, request)
    assert body["digest"] == preview["digest"]
    saved = client.post(path, json=body, headers=headers)
    assert saved.status_code == 200, saved.text
    [record] = client.get(study.root + HISTORY).json()["designs"]
    assert record["warnings"] == warnings
    current, previous = _read(client, experiment)["revisions"][:2]
    assert previous == before
    assert not current["document"].get("model_factor_ids")
    assert {row["factor_id"]: row["coding"] for row in current["document"]["factor_codings"]} == {
        dose: "number",
        feed: "number",
    }


@pytest.mark.parametrize("study", ["grid"], indirect=True)
def test_adoption_discloses_automatic_coding_and_replacement_of_a_pinned_pair(study):
    client, experiment = study.client, study.experiment_id
    request = _planner_request(client, experiment, capacity=15)
    for axis in request["factors"]:
        axis.update(low="1", high="3")
    defaults = _read(client, experiment)["effects_factor_coding_suggestions"]
    assert [item["coding"] for item in defaults] == ["categories", "categories"]
    preview = client.post(study.root + "/design-proposals/preview", json=request).json()
    assert any(
        "automatic" in w and "numeric" in w and "Dose, Feed" in w for w in preview["warnings"]
    )

    pair = [axis["factor_id"] for axis in request["factors"]]
    study.write(
        "PUT",
        "/analysis-plan",
        {
            "document": {
                "schema_version": 1,
                "effects_model": "two_factor_interactions",
                "interaction_factor_ids": pair,
            },
            "reason": "Estimate the Dose by Feed interaction",
        },
    )
    path, headers, body, _ = _planner_preview(client, experiment, request)
    saved = client.post(path, json=body, headers=headers)
    assert saved.status_code == 200, saved.text
    [record] = client.get(study.root + HISTORY).json()["designs"]
    assert any("Dose × Feed" in w and "main effects" in w for w in record["warnings"])
    current, previous = _read(client, experiment)["revisions"][:2]
    assert previous["document"]["interaction_factor_ids"] == sorted(pair)
    assert current["document"]["effects_model"] == "main_effects"
    assert not current["document"].get("interaction_factor_ids")


@pytest.mark.core
def test_initial_sheet_saves_once_with_exact_order_roles_and_precision(planning):
    client, engine, actor = planning
    experiment = _planner_experiment(client)
    root = f"/api/experiments/{experiment}"
    request = _planner_request(
        client, experiment, count=6, capacity=8, centers=2, seed=17, placement="spaced"
    )
    request["factors"][0].update(low="2.000000000000000001", high="9.999999999999999999")
    original = _read(client, experiment)["current"]
    path, headers, body, reviewed = _planner_preview(
        client, experiment, request, key="full_factorial"
    )
    body["reason"] = "  Check curvature  "
    saved = client.post(path, json=body, headers=headers)
    assert saved.status_code == 200, saved.text
    counts = _counts(engine)
    replay = client.post(path, json=body, headers=headers)
    assert replay.headers["Command-Replayed"] == "true"
    assert replay.json() == saved.json()
    mismatch = client.post(path, json={**body, "reason": "Change the choice"}, headers=headers)
    assert mismatch.json()["detail"]["code"] == "idempotency_key_mismatch"
    assert _counts(engine) == counts
    assert saved.json()["result"]["record_revision"] == "3"
    assert saved.json()["result"]["context_revision"] == "3"
    units = client.get(root + "/design-units").json()["units"]
    cells = client.get(root + "/conditions").json()["assignments"]
    assert [u["position"] for u in units] == [1, 2, 3, 4, 5, 6]
    assert [u["position"] for u in units if u["design_role"] == "center_point"] == [2, 5]
    assert len(cells) == 12
    for unit, run in zip(units, reviewed["runs"], strict=True):
        assert unit["current_run_id"] is None
        assert (unit["sample_role"], unit["replicate_kind"]) == ("treatment", "independent")
        assert unit["design_role"] == ("center_point" if run["center"] else "factorial")
        assert {
            c["factor_id"]: c["value_numeric"]
            for c in cells
            if c["unit_id"] == unit["id"] and c["kind"] == "planned"
        } == run["settings"]
    assert client.get(root + "/effects/confirmations").json()["total"] == 0
    current, previous = _read(client, experiment)["revisions"]
    assert previous == original
    assert current["reason"] == "Check curvature"
    assert current["actor_principal_id"] == str(actor.id)
    change = client.get(root + "/activity").json()["changes"][0]
    assert change["receipt_id"] == saved.json()["receipt_id"]
    (record,) = client.get(root + HISTORY).json()["designs"]
    assert record["added_unit_ids"] == [unit["id"] for unit in units]
    assert record["proposal"] == reviewed
    assert record["preview_digest"] == body["digest"]
    assert record["request"]["reserve"] == 2
    assert record["revision_id"] == current["id"]
    assert record["prior_revision_id"] == previous["id"]
    assert not record["prior_captures"]
    assert (
        _refused(engine, "DELETE FROM experiment_changes WHERE id = :id", {"id": change["id"]})[0]
        == "23514"
    )


@pytest.mark.core
def test_mixed_adoption_retains_typed_settings_and_named_contrast(planning):
    client, _, _ = planning
    experiment, request = _mixed_preview(client, ("X", "Y"))
    root = f"/api/experiments/{experiment}"
    x, category = request["term"]
    y = request["factors"][1]["factor_id"]
    request.update(
        count=15, capacity=17, centers=3, placement="spaced", interaction_factor_ids=[x, category]
    )
    version = {"factors": [{"id": category, "name": "Lot"}]}
    assert _design_edit(client, experiment, "factors", version).status_code == 200
    factors = client.get(root + "/factors").json()["factors"]
    versions = {item["id"]: item["active_version"]["id"] for item in factors}
    prior = _read(client, experiment)["current"]
    path, headers, body, reviewed = _planner_preview(client, experiment, request)
    saved = client.post(path, json=body, headers=headers)
    assert saved.status_code == 200, saved.text
    units = client.get(root + "/design-units").json()["units"]
    cells = client.get(root + "/conditions").json()["assignments"]
    assert len(cells) == 45
    assert all(cell["kind"] == "planned" for cell in cells)
    assert all(c["factor_version"]["id"] == versions[c["factor_id"]] for c in cells)
    change = client.get(root + "/activity").json()["changes"][0]
    assert change["before"]["factor_versions"] == versions
    assert [u["position"] for u in units if u["design_role"] == "center_point"] == [3, 8, 13]
    for unit, run in zip(units, reviewed["runs"], strict=True):
        row = {c["factor_id"]: c for c in cells if c["unit_id"] == unit["id"]}
        assert row[category]["value_numeric"] is None
        assert row[category]["value_categorical"] == run["settings"][category]
        for axis in (x, y):
            assert row[axis]["value_categorical"] is None
            assert row[axis]["value_numeric"] == run["settings"][axis]
    analysis = _read(client, experiment)
    current, previous = analysis["revisions"]
    assert previous == prior
    plan = current["document"]
    assert plan["effects_model"] == "two_factor_interactions"
    assert plan["interaction_factor_ids"] == sorted([x, category])
    assert {c["factor_id"]: c["coding"] for c in plan["factor_codings"]} == {
        x: "number",
        y: "number",
        category: "categories",
    }
    labels = next(f for f in analysis["equivalence_factors"] if f["id"] == category)
    assert labels["levels"] == ["01", "1", "10"]
    edit = {"factors": [{"id": category, "name": "Renamed"}]}
    assert _design_edit(client, experiment, "factors", edit).status_code == 200
    replay = client.post(path, json=body, headers=headers)
    assert replay.json() == saved.json()
    (record,) = client.get(root + HISTORY).json()["designs"]
    assert record["preview_digest"] == body["digest"]
    assert record["factor_labels"][category] == "Lot"
    assert record["request"]["categorical"]["levels"] == ["10", "01", "1"]
    assert record["proposal"] == reviewed
    assert record["proposal"]["mixed"]["comparisons"][0] == {
        "term": [x, category],
        "levels": ["01", "1"],
        "at": {},
    }


@pytest.mark.reference
@pytest.mark.parametrize("study", ["factorial"], indirect=True)
def test_followup_retains_fit_control_and_limits_even_with_identical_declarations(study):
    client, experiment = study.client, study.experiment_id
    first = client.get(study.root + "/design-units").json()["units"][0]
    study.write("PUT", "/design-units", {"units": [{"id": first["id"], "sample_role": "control"}]})
    response = study.effects()["response_id"]
    request = _planner_request(
        client, experiment, response_id=response, capacity=14, block_label="Phase 2"
    )
    document = {
        "schema_version": 1,
        "effects_model": "main_effects",
        "factor_codings": [
            {"factor_id": axis["factor_id"], "coding": "number"} for axis in request["factors"]
        ],
        "response_limits": [{"response_id": response, "upper": 9}],
    }
    study.write("PUT", "/analysis-plan", {"document": document})
    study.refresh(study.run_ids)
    original = study.effects()
    assert original["outcome"] == "fitted"
    before = _read(client, experiment)["current"]
    path, headers, body, reviewed = _planner_preview(client, experiment, request)
    saved = client.post(path, json=body, headers=headers)
    assert saved.status_code == 200, saved.text
    revision, prior, *_ = _read(client, experiment)["revisions"]
    assert prior == before
    assert revision["document"] == prior["document"]
    assert revision["control"] == prior["control"]
    assert revision["control"]["status"] == "identified"
    assert revision["revision"] == prior["revision"] + 1
    assert revision["after_results"]
    assert revision["results_evidence"][response]["result_count"] == 8
    (record,) = client.get(study.root + HISTORY).json()["designs"]
    assert record["proposal"] == reviewed
    assert record["prior_captures"] == revision["effects_captures"]
    assert record["response_unit_symbol"] == "g/L"
    assert record["response_scale"] == "raw"
    units = client.get(study.root + "/design-units").json()["units"]
    assert [u["block_label"] for u in units[8:]] == ["Phase 2"] * 4
    assert study.effects()["refusal"]["reason"] == "empty_cell"
    payload = client.get(_capture_path(study, record["prior_captures"][response])).json()
    assert payload["plan_revision_id"] == prior["id"]
    _assert_payload(payload["response"], original)


@pytest.mark.reference
@pytest.mark.parametrize("study", ["c12"], indirect=True)
def test_repair_recovers_the_selected_product_without_overwriting_losses(study, scalar_fixture):
    missing, pair = _screen(study)
    client, experiment = study.client, study.experiment_id
    original = study.effects()
    response = original["response_id"]
    request = _planner_request(
        client,
        experiment,
        count=2,
        capacity=16,
        response_id=response,
        block_label="Follow-up",
        model="two_factor_interactions",
        interaction_factor_ids=pair,
        term=pair,
        effect=1,
    )
    short = client.post(study.root + "/design-proposals/preview", json=request).json()
    assert (short["existing_count"], short["contributing_count"]) == (12, 10)
    assert (short["baseline"]["rank"], short["baseline"]["columns"]) == (9, 10)
    assert not short["baseline"]["estimable"]
    assert short["baseline"]["worst_loss_estimable"] is None
    two = {item["key"]: item["metrics"] for item in short["proposals"]}
    assert (two["repeats"]["rank"], two["repeats"]["residual_df"]) == (11, 1)
    assert two["repeats"]["power"] == pytest.approx(0.119052983)
    longer = {**request, "count": 6, "capacity": 20}
    long = client.post(study.root + "/design-proposals/preview", json=longer).json()
    six = {item["key"]: item for item in long["proposals"]}
    for key in ("targeted", "repeats", "foldover"):
        assert six[key]["metrics"]["residual_df"] == 5
        assert six[key]["alternative_phase"]["residual_df"] == 6
        assert six[key]["efficiency"]["fixed_count"] == 10
        assert six[key]["efficiency"]["added_count"] == 6
    assert six["repeats"]["metrics"]["power"] == pytest.approx(0.477617974)
    assert six["targeted"]["metrics"]["power"] == pytest.approx(0.87308, abs=1e-5)
    assert six["foldover"]["metrics"]["power"] == pytest.approx(0.844215, abs=1e-5)
    assert six["foldover"]["metrics"]["worst_loss_power"] == pytest.approx(0.665545, abs=1e-5)
    assert six["targeted"]["metrics"]["worst_loss_full_rank"]
    assert six["targeted"]["metrics"]["worst_loss_power"] == pytest.approx(0.73886, abs=1e-5)
    assert six["targeted"]["metrics"]["max_vif"] < 1.6

    path, headers, body, reviewed = _planner_preview(client, experiment, request, key="repair")
    saved = client.post(path, json=body, headers=headers)
    assert saved.status_code == 200, saved.text
    (record,) = client.get(study.root + HISTORY).json()["designs"]
    assert record["missing_unit_ids"] == missing
    assert record["baseline"]["rank"] == 9
    assert record["proposal"] == reviewed
    assert reviewed["metrics"]["power"] == pytest.approx(0.079905024)
    plan = _read(client, experiment)["current"]
    assert plan["document"]["interaction_factor_ids"] == sorted(pair)
    capture = _capture_path(study, record["prior_captures"][response])
    bindings = []
    with Session(study.engine) as db, db.begin():
        metric = db.get_one(MeasurementType, scalar_fixture.spec.input.metric_id)
        for i, (identity, row) in enumerate(
            zip(record["added_unit_ids"], reviewed["runs"], strict=True)
        ):
            run = retained_run(db, metric, name=f"Repair {i}")
            attach_retained_source(db, run, scalar_fixture.root, quota=False)
            values = row["settings"]
            set_retained_peak(db, run.id, 8 if values[pair[0]] == values[pair[1]] else 6)
            bindings.append({"unit_id": identity, "run_id": str(run.id)})
    study.write("POST", "/runs", {"bindings": bindings})
    study.refresh([row["run_id"] for row in bindings])
    combined = study.effects()
    assert combined["outcome"] == "fitted", combined["refusal"]
    fit = combined["fit"]
    assert (len(fit["units"]), fit["residual_df"]) == (12, 1)
    assert {row["unit_id"] for row in fit["left_out"]} == set(missing)
    assert [term["factors"] for term in fit["terms"] if len(term["factors"]) == 2] == [["X2", "X3"]]
    study.write(
        "PUT",
        "/design-units",
        {"units": [{"id": bindings[0]["unit_id"], "retire": True}]},
        status=409,
    )
    _assert_payload(client.get(capture).json()["response"], original)
    assert client.get(study.root + HISTORY).json()["designs"] == [record]


@pytest.mark.parametrize("study", ["factorial"], indirect=True)
def test_blank_validation_slot_and_frozen_prediction_survive_two_adoptions(study):
    client, experiment = study.client, study.experiment_id
    study.write(
        "PUT",
        "/design-units",
        {"units": [{"position": 9, "sample_role": "treatment", "design_role": "validation"}]},
    )
    refresh_effects_values(study, [10.1, 2.1, 1.9, 9.9, 9.9, 1.9, 2.1, 10.1])
    _, command, headers = _review(study, Dose="2", Feed="2")
    check = _commit(study, command, headers)
    request = _planner_request(client, experiment, capacity=20)
    for count in (10, 14):
        path, headers, body, _ = _planner_preview(client, experiment, request)
        saved = client.post(path, json=body, headers=headers)
        assert saved.status_code == 200, saved.text
        assert _history(study) == [check]
        page = client.get(study.root + HISTORY, params={"limit": 1}).json()
        assert page["designs"][0]["existing_count"] == count
    previous = client.get(study.root + HISTORY, params={"offset": 1}).json()
    assert previous["total"] == 2
    assert previous["designs"][0]["revision_id"] == page["designs"][0]["prior_revision_id"]
    change = client.get(study.root + "/activity").json()["changes"][0]
    assert list(change["before"]["confirmations"]) == [check["unit_id"]]
    validation = [
        unit for unit in change["before"]["prior_units"] if unit["design_role"] == "validation"
    ]
    assert [len(unit["conditions"]) for unit in validation] == [0, 2]
    study.write(
        "PUT",
        "/design-units",
        {"units": [{"id": check["unit_id"], "design_role": "factorial"}]},
        status=409,
    )
    assert _history(study) == [check]
