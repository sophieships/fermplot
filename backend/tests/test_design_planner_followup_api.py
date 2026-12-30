"""Fixed commitments, exact treatments and block sensitivity through the preview read."""

from collections import Counter
from decimal import Decimal
from operator import itemgetter

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import Unit
from app.services.scientific_admission import PREPARATION_CONCURRENT_LIMITS
from tests.analysis_plan_fixtures import study as study
from tests.planning_fixtures import _counts, _execution_rows, _planner_request, _planning_role
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.test_scientific_queries import _hold_preparation_slots

pytestmark = [pytest.mark.integration, pytest.mark.reference]


def _preview(study, body, code=200):
    result = study.client.post(study.root + "/design-proposals/preview", json=body)
    assert result.status_code == code, result.text
    assert "no-store" in result.headers["Cache-Control"]
    return result.json()


def _sheets(preview):
    return {sheet["key"]: sheet for sheet in preview["proposals"]}


@pytest.mark.parametrize("study", ["screening"], indirect=True)
def test_axial_followup_in_a_new_block_and_the_original_block(study):
    body = _planner_request(
        study.client,
        study.experiment_id,
        model="full_quadratic",
        count=6,
        centers=2,
        capacity=12,
        block_label="B",
        placement="spaced",
    )
    body["term"] *= 2
    a, b = (factor["factor_id"] for factor in body["factors"])
    preview = _preview(study, body)
    assert preview["remaining_capacity"] == 0
    assert preview["prediction_block"] == "B"
    assert (preview["baseline"]["rank"], preview["baseline"]["columns"]) == (4, 6)
    assert preview["baseline"]["mean_prediction_se"] is None
    sheet = _sheets(preview)["surface_points"]
    assert [i for i, run in enumerate(sheet["runs"]) if run["center"]] == [1, 4]
    assert [
        (r["settings"][a], r["settings"][b])
        for r in sorted(sheet["runs"], key=itemgetter("standard_order"))
    ] == [("10", "6"), ("6", "10"), ("2", "6"), ("6", "2"), ("6", "6"), ("6", "6")]
    assert sheet["shared_settings"] == 0
    assert sheet["metrics"]["rank"] == 7
    assert sheet["metrics"]["residual_df"] == 3
    assert sheet["metrics"]["worst_loss_full_rank"]
    assert sheet["efficiency"]["fixed_count"] == 6
    assert sheet["efficiency"]["added_count"] == 4
    same = _sheets(_preview(study, {**body, "block_label": None}))["surface_points"]
    assert same["metrics"] == sheet["alternative_phase"]
    assert same["metrics"]["residual_df"] == 4
    assert same["metrics"]["standard_error"] == pytest.approx(0.654653670708)
    assert same["metrics"]["worst_loss_power"] < same["metrics"]["power"]


@pytest.mark.parametrize("study", ["unexecuted-cell"], indirect=True)
def test_pending_coverage_retirement_and_unassigned_reserve(study):
    body = _planner_request(study.client, study.experiment_id, count=4, capacity=12)
    units = study.client.get(study.root + "/design-units").json()["units"]
    pending = units[-1]["id"]
    _execution_rows(
        study.engine, statuses=("archived", "completed"), experiment_id=study.experiment_id
    )
    planned = _preview(study, body)
    assert (planned["existing_count"], planned["contributing_count"]) == (6, 4)
    assert planned["remaining_capacity"] == 0
    assert planned["pending_unit_ids"] == [pending]
    assert (
        _preview(study, {**body, "capacity": 11}, 422)["detail"]["code"]
        == "invalid_experiment_design"
    )
    study.refresh(study.run_ids)
    body["response_id"] = study.effects()["response_id"]
    measured = _preview(study, body)
    assert (measured["existing_count"], measured["contributing_count"]) == (6, 3)
    assert measured["pending_unit_ids"] == [pending]
    assert measured["missing_unit_ids"] == []
    assert measured["missing_settings"] == []
    assert _sheets(measured)["full_factorial"]["metrics"]["residual_df"] == 4
    assert _sheets(measured)["surface_points"]["metrics"] is None
    assert "repair" not in _sheets(measured)
    study.write("PUT", "/design-units", {"units": [{"id": pending, "retire": True}]})
    updated = _preview(study, body)
    assert (updated["existing_count"], updated["remaining_capacity"]) == (5, 1)
    assert updated["pending_unit_ids"] == []
    assert _sheets(updated)["surface_points"]["metrics"]["residual_df"] == 4


def test_exact_repeats_foldovers_and_off_grid_history_share_one_pool(study):
    body = _planner_request(study.client, study.experiment_id, count=7, capacity=13)
    axis = body["factors"][0]
    identity = axis["factor_id"]
    base = Decimal("10000000000000000")
    axis.update(low=str(base), high=str(base + 1), step="0.1")
    units = study.client.get(study.root + "/design-units").json()["units"]
    study.write(
        "PUT",
        "/conditions",
        {
            "assignments": [
                {
                    "unit_id": unit["id"],
                    "factor_id": identity,
                    "kind": "planned",
                    "value_numeric": str(base + Decimal(offset)),
                }
                for unit, offset in zip(units, ("0", "0.1", "0.13", "0.5"), strict=True)
            ]
        },
    )
    preview = _preview(study, body)
    assert preview["contributing_count"] == 4
    assert any("steps" in warning for warning in preview["warnings"])
    plans = _sheets(preview)
    for key, expected in [("repeats", {"0", "0.1", "0.5"}), ("foldover", {"1", "0.9", "0.5"})]:
        rows = plans[key]["runs"]
        offsets = Counter(Decimal(run["settings"][identity]) - base for run in rows)
        assert set(offsets) == set(map(Decimal, expected))
        assert sorted(offsets.values()) == [2, 2, 3]
        assert not any(run["center"] for run in rows)
    for proposal in plans.values():
        assert proposal["efficiency"]["pool_size"] == 5
        assert proposal["efficiency"]["fixed_count"] == 4
        assert proposal["efficiency"]["added_count"] == 7
    assert preview["baseline"]["standard_error"] == pytest.approx(1.319105106063)
    axis["low"] = str(base + Decimal("0.1"))
    assert "original" in _preview(study, body, 422)["detail"]["message"]


def test_existing_factor_units_must_match_the_proposed_units(study):
    with Session(study.engine) as db:
        unit_id = db.scalars(select(Unit.id).where(Unit.symbol == "g/L")).one()
    request = _planner_request(study.client, study.experiment_id, capacity=10)
    update = {"id": request["term"][0], "unit_id": str(unit_id), "dimensionless": False}
    study.write("PUT", "/factors", {"factors": [update]})
    assert "units of measure differ" in _preview(study, request, 422)["detail"]["message"]


def test_numeric_forecast_warns_when_the_current_plan_codes_a_factor_as_categories(study):
    request = _planner_request(study.client, study.experiment_id, capacity=10)
    coding = {"factor_id": request["term"][0], "coding": "categories"}
    document = {"schema_version": 1, "factor_codings": [coding]}
    study.write("PUT", "/analysis-plan", {"document": document})
    preview = _preview(study, request)
    assert any("numeric" in w and "categories for Dose" in w for w in preview["warnings"])
    coding["coding"] = "number"
    study.write("PUT", "/analysis-plan", {"document": document})
    revised = _preview(study, request)
    assert revised["proposals"] == preview["proposals"]
    assert not any("categories for Dose" in w for w in revised["warnings"])
    assert revised["digest"] != preview["digest"]


@pytest.mark.parametrize("study", [("raw", "descriptive", "seeded")], indirect=True)
def test_viewer_can_compare_a_repair_only_with_preparation_capacity(study, scalar_fixture):
    request = _planner_request(
        study.client, study.experiment_id, response_id=study.effects()["response_id"], capacity=10
    )
    _planning_role(study.engine, scalar_fixture.actor, "viewer")
    before = _counts(study.engine)
    assert _preview(study, request)["contributing_count"] == 4
    _hold_preparation_slots(study.engine, PREPARATION_CONCURRENT_LIMITS["principal"])
    assert _preview(study, request, 429)["detail"]["code"] == "preparation_concurrency_exceeded"
    assert _counts(study.engine) == before


def test_grouped_and_incomplete_units_cannot_enter_the_independent_comparison(study):
    request = _planner_request(study.client, study.experiment_id, capacity=12)
    units = study.client.get(study.root + "/design-units").json()["units"]
    edit = {"id": units[0]["id"], "replicate_kind": "grouped", "replicate_group": "G"}
    study.write("PUT", "/design-units", {"units": [edit]})
    assert "independent" in _preview(study, request, 422)["detail"]["message"]
    changes = [
        {"id": units[0]["id"], "replicate_kind": "independent", "replicate_group": None},
        {"sample_role": "control", "position": 5, "replicate_kind": "independent"},
    ]
    study.write("PUT", "/design-units", {"units": changes})
    assert "unit 5" in _preview(study, request, 422)["detail"]["message"]
