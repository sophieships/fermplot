"""Request limits, cohort admission, and summary eligibility for treatment comparison."""

from statistics import mean, stdev
from uuid import UUID, uuid4

import pytest

from app.db.database import engine
from tests.assay_upload_fixtures import _upload_assays
from tests.planning_fixtures import _create, _execution_rows, plan_treatment_cohort
from tests.planning_fixtures import planning as planning
from tests.scientific_query_fixtures import METRIC_CODE, compare_treatment_cohort, comparison_body
from tests.test_run_comparison_assays import assay_auth as assay_auth
from tests.test_run_comparison_treatments import _channel
from tests.unit_resolution_support import create_run, ingest

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("series_key", ["series", "assay_series"])
def test_treatment_summaries_match_run_summaries_when_bad_readings_are_plotted(
    client, assay_auth, series_key
):
    client.headers["Authorization"] = assay_auth
    runs = [create_run("Run A"), create_run("Run B")]
    plan_treatment_cohort(client, runs, ["1", "1"])
    readings = [[(0, 1, "good"), (2, 3, "good"), (4, 100, "bad")], [(0, 2, "good"), (2, 4, "good")]]
    for run_id, rows in zip(runs, readings, strict=True):
        if series_key == "series":
            _channel(engine, run_id, rows, code="glucose")
        else:
            csv = "".join(
                f"S-{h},,{h},glucose,{value},g/L,{quality}\n" for h, value, quality in rows
            )
            _upload_assays(client, assay_auth, run_id, csv)

    options = {"metrics": ["glucose"], "quality": ["good", "suspect", "bad"]}
    sparse = comparison_body(compare_treatment_cohort(client, runs, group_by="run", **options))
    native = [series["summary"] for series in sparse[series_key]]
    assert [item["max"] for item in native] == [3, 4]
    assert [item["last"] for item in native] == [3, 4]

    for include_members in (False, True):
        body = comparison_body(
            compare_treatment_cohort(client, runs, include_members=include_members, **options)
        )
        [summary] = body["treatment_summaries"]
        for statistic in ("last", "min", "max", "mean"):
            values = [item[statistic] for item in native]
            assert summary[statistic] == pytest.approx(
                {
                    "n": len(values),
                    "mean": mean(values),
                    "sd": stdev(values),
                    "min": min(values),
                    "max": max(values),
                }
            )
        [line] = body["treatment_series"]
        [grid] = body["treatment_grids"]
        assert line["mean"][grid["times"].index(4)] == 100
        if include_members:
            assert [series["summary"] for series in body[series_key]] == native


@pytest.mark.reference
def test_treatment_endpoints_skip_filtered_numbers_and_withhold_unread_values(planning):
    client, engine, _ = planning
    filtered, unread = _execution_rows(engine, statuses=("completed",) * 2)
    plan_treatment_cohort(client, [filtered, unread], ["1", "1"])
    _channel(engine, filtered, [(1, 3, "good"), (2, 100, "suspect")])
    _channel(engine, unread, [(1, 5, "good"), (2, None, "good")])
    body = comparison_body(
        compare_treatment_cohort(
            client,
            [filtered, unread],
            quality=["good"],
            include_members=True,
            at_times=[{"metric_code": METRIC_CODE, "requested_hours": 2}],
        )
    )
    assert {s["run_id"]: s["summary"]["last"] for s in body["series"]} == {
        filtered: 3,
        unread: None,
    }
    [summary] = body["treatment_summaries"]
    assert (summary["last"]["n"], summary["last"]["mean"]) == (1, 3)
    [cell] = body["at_time_results"]
    assert (cell["n"], cell["mean"]) == (1, 3)
    assert cell["excluded_runs"] == [{"run_id": unread, "reason": "no_value"}]


def test_treatment_reading_limit_counts_channels_and_assays_before_hydrating(
    client,
    assay_auth,
    monkeypatch,
):
    client.headers["Authorization"] = assay_auth
    run_id = create_run("Reading limit")
    plan_treatment_cohort(client, [run_id], ["1"])
    _upload_assays(
        client, assay_auth, run_id, "A,,0,glucose,10,g/L,good\nB,,1,glucose,12,g/L,good\n"
    )
    job = ingest(
        client,
        assay_auth,
        "channel.csv",
        "Time (h),Glucose (g/L),pH\n0,20,6.0\n1,22,6.5\n",
        run_id,
    )
    assert job["status"] == "completed", job

    monkeypatch.setattr("app.services.comparison_treatments.MAX_TREATMENT_READINGS", 4)
    for include_members in (False, True):
        body = comparison_body(
            compare_treatment_cohort(
                client, [run_id], metrics=["glucose"], include_members=include_members
            )
        )
        assert {line["mean"][0] for line in body["treatment_series"]} == {10, 20}
        assert ("series" in body) == ("assay_series" in body) == include_members

    def reject_hydration(*args, **kwargs):
        pytest.fail("The over-limit request fetched channel arrays")

    monkeypatch.setattr("app.services.series_queries.read_channel_series", reject_hydration)
    for options in (
        {"metrics": None},
        {"metrics": ["glucose"], "at_times": [{"metric_code": "glucose", "requested_hours": 0}]},
        {"metrics": None, "include_members": True},
    ):
        response = compare_treatment_cohort(client, [run_id], **options)
        assert response.status_code == 422, response.text
        assert response.json()["detail"] == {
            "code": "comparison_treatment_readings",
            "message": "Treatment comparisons can read up to 4 readings.",
            "max_readings": 4,
        }


def test_run_and_treatment_caps_and_absolute_refusal(planning):
    client, engine, _ = planning
    runs = _execution_rows(engine, statuses=("completed",) * 13)
    plan_treatment_cohort(client, runs, [str(i) for i in range(13)])
    too_many_runs = compare_treatment_cohort(client, [str(uuid4()) for _ in range(49)])
    too_many_treatments = compare_treatment_cohort(client, runs)
    for response in (too_many_runs, too_many_treatments):
        assert response.status_code == 422, response.text
        detail = response.json()["detail"]
        assert (detail["code"], detail["max_runs"], detail["max_treatments"]) == (
            "comparison_treatment_cap",
            48,
            12,
        )
    assert compare_treatment_cohort(client, runs, group_by="run").status_code == 422
    response = compare_treatment_cohort(client, runs[:1], alignment="absolute")
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "comparison_treatment_alignment"


def test_current_references_are_admitted_and_unrelated_runs_are_refused(planning):
    client, engine, _ = planning
    [home] = _execution_rows(engine)
    experiment, _, _ = plan_treatment_cohort(client, [home], ["1"])
    other = _create(client, key="other-experiment", name="Other experiment").json()["result"]["id"]
    reference, unrelated = _execution_rows(
        engine, statuses=("completed",) * 2, experiment_id=UUID(other)
    )
    response = compare_treatment_cohort(client, [home, unrelated])
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "comparison_treatment_experiments"
    assert compare_treatment_cohort(client, [home, str(uuid4())]).status_code == 404
    response = client.post(
        f"/api/experiments/{experiment}/reference-runs",
        headers={
            "Idempotency-Key": str(uuid4()),
            "If-Match": client.get(f"/api/experiments/{experiment}").headers["ETag"],
        },
        json={"run_id": reference, "label": "Current reference", "position": 1},
    )
    assert response.status_code == 200, response.text
    body = comparison_body(compare_treatment_cohort(client, [home, reference]))
    assert [(x["kind"], x["run_ids"]) for x in body["treatments"]] == [
        ("planned", [home]),
        ("reference_run", [reference]),
    ]
