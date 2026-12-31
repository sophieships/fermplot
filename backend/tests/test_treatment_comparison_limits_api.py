"""The size bounds of a saved treatment comparison and of a report that holds it."""

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType
from tests.artifact_fixtures import ORIGIN, _create
from tests.artifact_fixtures import series_study as series_study
from tests.condition_fixtures import _assign, _condition_cells
from tests.report_publication_fixtures import _artifact, _pin, _publish
from tests.scientific_read_fixtures import FixtureReading, establish_scientific_read_fixture
from tests.treatment_comparison_fixtures import TITER_VALUES, review_treatments, reviewed_spec
from tests.treatment_comparison_fixtures import grouped_study as grouped_study

pytestmark = pytest.mark.integration

RUNS, GROUPS, MINUTES = 48, 12, 340


def _review_full_cohort(study):
    """Review the most runs and groups Compare accepts, each run sampled every minute."""
    levels = [str(index % GROUPS) for index in range(RUNS)]
    _assign(study, _condition_cells(study, "Setpoint", levels))
    with Session(study.engine) as db, db.begin():
        metric = db.get_one(MeasurementType, study.catalogue["metric_id"])
        establish_scientific_read_fixture(
            db,
            readings=[
                FixtureReading(
                    workspace_id=study.actor.active_workspace.id,
                    run_id=run_id,
                    measurement_type_id=metric.id,
                    measurement_type_version=metric.current_version,
                    unit_id=study.catalogue["unit_id"],
                    time_hours=minute / 60,
                    ts_utc=ORIGIN + timedelta(minutes=minute),
                    value_numeric=(index + 1) / 7 + minute / 90,
                    quality="good",
                )
                for index, run_id in enumerate(study.run_ids)
                for minute in range(1, MINUTES)
            ],
        )
    return review_treatments(study)


def _board(study, artifact, head, copies):
    items = [_pin(f"chart-{index}", artifact, head) for index in range(copies)]
    board = study.client.post(
        "/api/boards",
        headers={"Idempotency-Key": f"board-{artifact['id']}-{copies}"},
        json={
            "title": "Titer study",
            "items": [
                {
                    "item_key": item["item_key"],
                    "artifact_id": artifact["id"],
                    "binding": "pinned",
                    "pinned_materialization_id": head["id"],
                }
                for item in items
            ],
        },
    )
    assert board.status_code == 201, board.text
    return _publish(study, items, board=board.json()["result"]["id"])


@pytest.mark.parametrize("series_study", [((1.0,),) * RUNS], indirect=True)
def test_the_largest_cohort_saves_whole_and_counts_against_the_report(series_study, monkeypatch):
    monkeypatch.setenv("FEATURE_REPORTS_ENABLED", "true")
    study = series_study
    compared = _review_full_cohort(study)
    chart, saved = _artifact(study, reviewed_spec(compared))

    payload = saved["payload"]
    [grid] = payload["treatment_grids"]
    assert len(payload["treatments"]) == GROUPS
    assert grid["times"] == pytest.approx([minute / 60 for minute in range(MINUTES)])
    assert payload["treatment_series"] == compared["treatment_series"]
    assert {n for line in payload["treatment_series"] for n in line["n"]} == {RUNS // GROUPS}
    assert payload["retained_point_count"] == GROUPS * MINUTES

    accepted = _board(study, chart, saved, 23)
    assert accepted.status_code == 201, accepted.text
    edition = study.client.get(f"/api/report-publications/{accepted.json()['result']['id']}").json()
    counts = edition["manifest"]["counts"]
    assert (counts["chart_panels"], counts["retained_points"]) == (23, 23 * GROUPS * MINUTES)

    refused = _board(study, chart, saved, 24)
    assert refused.status_code == 413, refused.text
    assert refused.json()["detail"] == {
        "code": "publication_too_large",
        "budget": "retained_points",
        "used": 24 * GROUPS * MINUTES,
    }


@pytest.mark.parametrize("series_study", [TITER_VALUES], indirect=True)
def test_a_comparison_over_the_payload_limit_is_refused_whole(grouped_study, monkeypatch):
    study = grouped_study
    spec = reviewed_spec(review_treatments(study))
    monkeypatch.setattr("app.services.artifact_preparation.PAYLOAD_BYTES", 4096)

    refused = _create(study, spec)

    assert refused.status_code == 413, refused.text
    detail = refused.json()["detail"]
    assert (detail["code"], detail["max_payload_bytes"]) == ("artifact_payload_too_large", 4096)
    assert detail["payload_bytes"] > 4096
    assert study.client.get("/api/artifacts").json()["items"] == []


@pytest.mark.parametrize("series_study", [TITER_VALUES], indirect=True)
def test_every_drawn_panel_counts_against_the_report(grouped_study):
    study = grouped_study
    chart, saved = _artifact(study, reviewed_spec(review_treatments(study)))
    assert len(saved["payload"]["display"]["panel_ids"]) == 2

    assert _board(study, chart, saved, 12).status_code == 201
    refused = _board(study, chart, saved, 13)

    assert refused.status_code == 413, refused.text
    assert refused.json()["detail"] == {
        "code": "publication_too_large",
        "budget": "chart_panels",
        "used": 26,
    }


@pytest.mark.parametrize("series_study", [TITER_VALUES], indirect=True)
def test_a_comparison_with_more_inputs_than_a_manifest_can_pin_is_refused(
    grouped_study, monkeypatch
):
    study = grouped_study
    spec = reviewed_spec(review_treatments(study))
    monkeypatch.setattr("app.services.artifact_treatment_comparison.MAX_INPUT_EDGES", 5)

    refused = _create(study, spec)

    assert refused.status_code == 413, refused.text
    detail = refused.json()["detail"]
    assert (detail["code"], detail["limit"]) == ("artifact_too_many_inputs", 5)
    assert detail["used"] > 5
    assert study.client.get("/api/artifacts").json()["items"] == []


@pytest.mark.parametrize("series_study", [TITER_VALUES], indirect=True)
def test_a_definition_over_the_live_run_limit_is_refused_as_compare_refuses_it(grouped_study):
    study = grouped_study
    spec = reviewed_spec(review_treatments(study))
    spec["request"]["run_ids"] = [str(uuid4()) for _ in range(RUNS + 1)]

    refused = _create(study, spec)
    live = study.client.post(
        "/api/runs/compare",
        json={
            **spec["request"],
            "series_representation": "acquisition-v2",
            "group_by": "treatment",
        },
    )

    assert refused.status_code == live.status_code == 422
    assert refused.json()["detail"] == live.json()["detail"]
    assert refused.json()["detail"]["max_runs"] == RUNS
