"""Treatment comparison admission, interpolation, and statistics on the API."""

from datetime import datetime, timedelta
from math import exp, sqrt
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.database import SessionLocal
from app.models.domain import AssayResult, MeasurementType, Run, RunEvent
from tests.planning_fixtures import _design_edit, _execution_rows, plan_treatment_cohort
from tests.planning_fixtures import planning as planning
from tests.scientific_query_fixtures import (
    ANCHOR,
    BASE_TS,
    METRIC_CODE,
    _metric_type,
    compare_cohort,
    compare_treatment_cohort,
    comparison_body,
)
from tests.scientific_read_fixtures import curated_measurement, establish_scientific_read_fixture
from tests.test_run_comparison_assays import _upload_assays
from tests.test_run_comparison_assays import assay_auth as assay_auth
from tests.unit_resolution_support import create_run, ingest, manual_result, manual_sample

pytestmark = pytest.mark.integration

CLOCK = "2026-04-02T15:00:00+00:00"


def _channel(
    engine,
    run_id,
    data,
    *,
    code=METRIC_CODE,
    new_acquisition=False,
    anchor=None,
    timestamped=False,
):
    with Session(engine) as db:
        run = db.get(Run, UUID(run_id))
        assert run is not None
        metric = (
            _metric_type(db)
            if code == METRIC_CODE
            else db.scalar(select(MeasurementType).filter_by(code=code))
        )
        if anchor is not None:
            db.add(
                RunEvent(
                    run_id=run.id,
                    event_type=ANCHOR,
                    event_ts_utc=BASE_TS + timedelta(hours=anchor),
                    time_source="manual",
                )
            )
        readings = []
        for hours, value, quality in data:
            reading = curated_measurement(
                run,
                metric,
                time_hours=hours,
                value=value,
                quality=quality,
                ts_utc=BASE_TS + timedelta(hours=hours)
                if anchor is not None or timestamped
                else None,
            )
            if value is None:
                reading.value_text = "not recorded"
                reading.value_condition = "invalid_lexical"
            readings.append(reading)
        establish_scientific_read_fixture(db, readings=readings, new_acquisition=new_acquisition)
        db.commit()


def _point(grid, line, hour):
    index = grid["times"].index(hour)
    return tuple(line[key][index] for key in ("n", "mean", "sd", "min", "max"))


@pytest.mark.reference
def test_three_replicates_report_sample_spread_and_t_interval(planning):
    client, engine, _ = planning
    run_ids = _execution_rows(engine, statuses=("completed",) * 3)
    plan_treatment_cohort(client, run_ids, ["1"] * 3)
    for run_id, value in zip(run_ids, [4.1, 4.5, 3.7], strict=True):
        _channel(engine, run_id, [(0, value, "good")])

    body = comparison_body(compare_treatment_cohort(client, run_ids))
    [treatment] = body["treatments"]
    [grid], [line] = body["treatment_grids"], body["treatment_series"]
    assert body["alignment"]["interpolation"] == "linear_bracketed"
    assert (treatment["label"], treatment["run_ids"]) == ("Setpoint 1", run_ids)
    assert line["run_ids"] == run_ids and line["excluded_runs"] == []
    assert line["panel_id"] == grid["panel_id"] and line["treatment_id"] == treatment["id"]
    assert _point(grid, line, 0) == pytest.approx((3, 4.1, 0.4, 3.7, 4.5))
    quantile = body["t_quantiles"]["3"]
    assert quantile == pytest.approx(4.302653)
    offset = quantile * line["sd"][0] / sqrt(3)
    assert (line["mean"][0] - offset, line["mean"][0] + offset) == pytest.approx(
        (3.106, 5.094), abs=0.0004
    )


def test_default_and_explicit_run_mode_have_the_same_sparse_wire_response(planning):
    client, engine, _ = planning
    [run_id] = _execution_rows(engine)
    experiment, factor, units = plan_treatment_cohort(client, [run_id], ["1"])
    _channel(engine, run_id, [(0, 2.0, "good"), (2, 6.0, "good")])
    default = compare_cohort(client, [run_id], event_anchor_kind=None)
    by_run = compare_treatment_cohort(client, [run_id], group_by="run")
    body = comparison_body(default)
    assert default.content == by_run.content
    assert (
        compare_treatment_cohort(client, [run_id], group_by="run", include_members=True).content
        == default.content
    )
    assert body["alignment"] == {
        "mode": "relative",
        "x_field": "times",
        "sparse": True,
        "interpolation": "none",
    }
    assert "group_by" not in body["request"]
    assert (
        not {"treatments", "treatment_summaries", "treatment_series", "t_quantiles"} & body.keys()
    )
    assert "treatment_grids" not in body
    [series] = body["series"]
    assert (series["times"], series["values"]) == ([0.0, 2.0], [2.0, 6.0])

    treatment = comparison_body(compare_treatment_cohort(client, [run_id]))
    assert body["fingerprint"] != treatment["fingerprint"]
    [grid], [line] = treatment["treatment_grids"], treatment["treatment_series"]
    assert _point(grid, line, 0) == (1, 2, None, None, None)
    assert treatment["t_quantiles"] == {}
    assert "series" not in treatment
    changed = _design_edit(
        client,
        experiment,
        "conditions",
        {
            "assignments": [
                {
                    "unit_id": units[0]["id"],
                    "factor_id": factor["id"],
                    "kind": "planned",
                    "value_numeric": "2",
                }
            ]
        },
    )
    assert changed.status_code == 200, changed.text
    assert (
        comparison_body(compare_treatment_cohort(client, [run_id]))["fingerprint"]
        != treatment["fingerprint"]
    )
    assert compare_cohort(client, [run_id], event_anchor_kind=None).content == default.content


def test_summaries_pool_run_maxima_and_at_time_withholds_a_tied_member(planning):
    client, engine, _ = planning
    first, second = _execution_rows(engine, statuses=("completed",) * 2)
    plan_treatment_cohort(client, [first, second], ["1", "1"])
    _channel(engine, first, [(20, 10, "good"), (40, 6, "good")])
    _channel(engine, second, [(20, 6, "good"), (30, 8, "good"), (40, 10, "good")])
    body = comparison_body(
        compare_treatment_cohort(
            client,
            [first, second],
            at_times=[
                *({"metric_code": METRIC_CODE, "requested_hours": h} for h in (20, 30, 41, 42)),
                {"metric_code": "unmeasured", "requested_hours": 20},
            ],
        )
    )

    [line], [summary] = body["treatment_series"], body["treatment_summaries"]
    assert summary["treatment_id"] == line["treatment_id"]
    assert summary["panel_id"] == line["panel_id"]
    assert max(value for value in line["mean"] if value is not None) == 8
    assert summary["max"] == {"n": 2, "mean": 10, "sd": 0, "min": 10, "max": 10}
    assert summary["min"]["mean"] == 6
    assert summary["mean"]["mean"] == 8
    assert summary["last"]["sd"] == pytest.approx(sqrt(8))

    exact, tied, boundary, outside, missing = body["at_time_results"]
    assert exact["treatment_id"] == line["treatment_id"]
    assert (exact["n"], exact["mean"], exact["excluded_runs"]) == (2, 8, [])
    assert boundary["n"] == 2
    assert (tied["n"], tied["mean"], tied["sd"], tied["min"], tied["max"]) == (
        1,
        8,
        None,
        None,
        None,
    )
    assert tied["excluded_runs"] == [{"run_id": first, "reason": "tie"}]
    assert (outside["n"], outside["mean"]) == (0, None)
    assert outside["excluded_runs"] == [
        {"run_id": run_id, "reason": "out_of_tolerance"} for run_id in (first, second)
    ]
    assert (missing["n"], missing["mean"]) == (0, None)
    assert missing["excluded_runs"] == [
        {"run_id": run_id, "reason": "no_value"} for run_id in (first, second)
    ]


def test_cohort_size_drops_only_after_a_run_ends_or_on_its_missing_panel(planning):
    client, engine, _ = planning
    run_ids = _execution_rows(engine, statuses=("completed",) * 3)
    plan_treatment_cohort(client, run_ids, ["1"] * 3)
    readings = [[(96, 4), (120, 5)], [(96, 4.4), (120, 5.4)], [(96, 3)]]
    for run_id, points in zip(run_ids, readings, strict=True):
        _channel(engine, run_id, [(hour, value, "good") for hour, value in points])
    for run_id in run_ids[:2]:
        _channel(engine, run_id, [(96, 5, "good")], code="ph")
    body = comparison_body(compare_treatment_cohort(client, run_ids, metrics=[METRIC_CODE, "ph"]))
    grids = {grid["panel"]["metric_code"]: grid for grid in body["treatment_grids"]}
    lines = {line["panel_id"]: line for line in body["treatment_series"]}
    grid = grids[METRIC_CODE]
    line = lines[grid["panel_id"]]
    assert _point(grid, line, 96) == pytest.approx((3, 3.8, 0.721110, 3, 4.4))
    assert _point(grid, line, 120) == pytest.approx((2, 5.2, 0.2828427, 5, 5.4))
    offset = body["t_quantiles"]["2"] * line["sd"][-1] / sqrt(2)
    assert (5.2 - offset, 5.2 + offset) == pytest.approx((2.659, 7.741), abs=0.0004)
    assert line["run_ids"] == run_ids
    assert _point(grids["ph"], lines[grids["ph"]["panel_id"]], 96) == (2, 5, 0, 5, 5)
    assert lines[grids["ph"]["panel_id"]]["excluded_runs"] == [
        {"run_id": run_ids[2], "reason": "no_readings"}
    ]


@pytest.mark.parametrize("break_kind", ["long_gap", "unavailable", "excluded_quality"])
def test_channel_breaks_do_not_interpolate(planning, break_kind):
    client, engine, _ = planning
    [first, second] = _execution_rows(engine, statuses=("completed",) * 2)
    plan_treatment_cohort(client, [first, second], ["1", "1"])
    end = 8 if break_kind == "long_gap" else 4
    gaps = [(0, 10, "good"), (1, 11, "good"), (end - 1, 13, "good"), (end, 14, "good")]
    if break_kind == "unavailable":
        gaps.append((2, None, "good"))
    elif break_kind == "excluded_quality":
        gaps.append((2, 12, "bad"))
    _channel(engine, first, gaps)
    _channel(engine, second, [(hour, 30, "good") for hour in range(end + 1)])
    body = comparison_body(compare_treatment_cohort(client, [first, second]))
    [grid], [line] = body["treatment_grids"], body["treatment_series"]
    assert grid["times"] == list(range(end + 1))
    assert _point(grid, line, 2) == (1, 30, None, None, None)
    assert _point(grid, line, end) == pytest.approx((2, 22, 11.3137085, 14, 30))


def test_panel_grid_is_shared_and_uses_full_resolution_channel_readings(planning):
    client, engine, _ = planning
    [first, second] = _execution_rows(engine, statuses=("completed",) * 2)
    plan_treatment_cohort(client, [first, second], ["1", "2"])
    _channel(engine, first, [(h, {1: -10, 2: 10, 3: 2}.get(h, 0), "good") for h in range(20)])
    _channel(engine, second, [(h, 20, "good") for h in range(0, 20, 2)])
    run_body = comparison_body(
        compare_treatment_cohort(client, [first], group_by="run", max_points_per_series=10)
    )
    assert 3 not in run_body["series"][0]["times"]
    body = comparison_body(
        compare_treatment_cohort(
            client, [first, second], max_points_per_series=10, include_members=True
        )
    )
    [grid] = body["treatment_grids"]
    a, b = body["treatment_series"]
    assert a["panel_id"] == b["panel_id"] == grid["panel_id"]
    assert grid["times"] == [0, 3, 6, 9, 12, 15, 18]
    assert _point(grid, a, 3) == (1, 2, None, None, None)
    assert _point(grid, b, 3) == (1, 20, None, None, None)
    [member] = [series for series in body["series"] if series["run_id"] == first]
    assert member["times"] == run_body["series"][0]["times"]
    summary = next(
        item for item in body["treatment_summaries"] if item["treatment_id"] == a["treatment_id"]
    )
    assert summary["mean"] == {"n": 1, "mean": 0.1, "sd": None, "min": None, "max": None}


@pytest.mark.reference
def test_all_bad_channel_acquisition_does_not_exclude_its_run(planning):
    client, engine, _ = planning
    first, second = _execution_rows(engine, statuses=("completed",) * 2)
    plan_treatment_cohort(client, [first, second], ["1", "1"])
    _channel(engine, first, [(0, 10, "good"), (1, 12, "good")])
    _channel(engine, first, [(0, 100, "bad"), (1, 120, "bad")], new_acquisition=True)
    _channel(engine, second, [(0, 20, "good"), (1, 22, "good")])

    sparse = comparison_body(compare_treatment_cohort(client, [first, second], group_by="run"))
    assert {item["run_id"]: item["values"] for item in sparse["series"]} == {
        first: [10, 12],
        second: [20, 22],
    }
    body = comparison_body(
        compare_treatment_cohort(
            client,
            [first, second],
            at_times=[{"metric_code": METRIC_CODE, "requested_hours": 0}],
        )
    )
    [grid], [line] = body["treatment_grids"], body["treatment_series"]
    assert grid["times"] == [0, 1]
    assert line["run_ids"] == [first, second]
    assert line["excluded_runs"] == []
    assert line["n"] == [2, 2]
    assert line["mean"] == [15, 17]
    [at_time] = body["at_time_results"]
    assert (at_time["n"], at_time["mean"], at_time["excluded_runs"]) == (2, 15, [])


@pytest.mark.parametrize(
    ("second_quality", "selected"),
    [("good", None), ("bad", ["good", "suspect", "bad"])],
)
def test_two_usable_channel_acquisitions_withhold_the_line_and_the_cell(
    planning, second_quality, selected
):
    client, engine, _ = planning
    first, second = _execution_rows(engine, statuses=("completed",) * 2)
    plan_treatment_cohort(client, [first, second], ["1", "1"])
    _channel(engine, first, [(0, 10, "good")])
    _channel(engine, first, [(0, 100, second_quality)], new_acquisition=True)
    _channel(engine, second, [(0, 20, "good")])
    body = comparison_body(
        compare_treatment_cohort(
            client,
            [first, second],
            quality=selected,
            at_times=[{"metric_code": METRIC_CODE, "requested_hours": 0}],
        )
    )
    [line], [at_time] = body["treatment_series"], body["at_time_results"]
    for result in (line, at_time):
        assert result["excluded_runs"] == [{"run_id": first, "reason": "multiple_series"}]
    assert (line["n"], line["mean"]) == ([1], [20])
    assert (at_time["n"], at_time["mean"]) == (1, 20)


def test_cells_read_the_nearest_observation_where_the_line_interpolates(planning):
    client, engine, _ = planning
    [run_id] = _execution_rows(engine)
    plan_treatment_cohort(client, [run_id], ["1"])
    _channel(engine, run_id, [(0, 10, "good"), (1, 20, "good"), (2, 30, "good")])
    _channel(engine, run_id, [(0.75, 500, "bad")], new_acquisition=True)
    body = comparison_body(
        compare_treatment_cohort(
            client,
            [run_id],
            at_times=[{"metric_code": METRIC_CODE, "requested_hours": 0.75}],
        )
    )
    [at_time] = body["at_time_results"]
    assert (at_time["n"], at_time["mean"]) == (1, 20)


def test_cells_without_a_usable_acquisition_name_the_missing_input(planning):
    client, engine, _ = planning
    unusable, untimed = _execution_rows(engine, statuses=("completed",) * 2)
    plan_treatment_cohort(client, [unusable, untimed], ["1", "1"])
    _channel(engine, unusable, [(1, 10, "bad")], anchor=0)
    _channel(engine, unusable, [(1, None, "good")], new_acquisition=True, timestamped=True)
    _channel(engine, untimed, [(1, 10, "bad")], anchor=0)
    _channel(engine, untimed, [(1, 10, "good")], new_acquisition=True)
    body = comparison_body(
        compare_treatment_cohort(
            client,
            [unusable, untimed],
            event_anchor_kind=ANCHOR,
            at_times=[{"metric_code": METRIC_CODE, "requested_hours": 1}],
        )
    )
    [at_time] = body["at_time_results"]
    assert (at_time["n"], at_time["mean"]) == (0, None)
    assert at_time["excluded_runs"] == [
        {"run_id": unusable, "reason": "no_value"},
        {"run_id": untimed, "reason": "missing_absolute_timestamps"},
    ]


def test_event_alignment_keeps_pre_anchor_times_and_reports_left_out_runs(planning):
    client, engine, _ = planning
    [first, second, third] = _execution_rows(engine, statuses=("completed",) * 3)
    plan_treatment_cohort(client, [first, second, third], ["1"] * 3)
    _channel(engine, first, [(1, 2, "good"), (3, 4, "good")], anchor=3)
    _channel(engine, second, [(1, 10, "good")])
    _channel(engine, third, [(1, 30, "good")], anchor=3)
    _channel(engine, third, [(1, 40, "good")], new_acquisition=True, timestamped=True)
    body = comparison_body(
        compare_treatment_cohort(client, [first, second, third], event_anchor_kind=ANCHOR)
    )
    [grid], [line] = body["treatment_grids"], body["treatment_series"]
    assert grid["panel"]["frame"] == "anchor_relative"
    assert grid["times"] == [-2, 0]
    assert line["mean"] == [2, 4]
    assert line["excluded_runs"] == [
        {"run_id": second, "reason": "no_anchor"},
        {"run_id": third, "reason": "multiple_series"},
    ]


def test_assays_use_the_sample_union_and_remain_separate_from_channels(client, assay_auth):
    client.headers["Authorization"] = assay_auth
    run_ids = [create_run("4 h sampling"), create_run("6 h sampling")]
    plan_treatment_cohort(client, run_ids, ["1", "1"])
    for run_id, interval in zip(run_ids, (4, 6), strict=True):
        _upload_assays(
            client,
            assay_auth,
            run_id,
            "".join(
                f"S-{h},,{h},glucose,{exp(0.2 * h)},g/L,good\n" for h in range(0, 13, interval)
            ),
        )
        job = ingest(
            client, assay_auth, "channel.csv", "Time (h),Glucose (g/L)\n0,20\n6,20\n12,20\n", run_id
        )
        assert job["status"] == "completed", job
    body = comparison_body(compare_treatment_cohort(client, run_ids, metrics=["glucose"]))
    grids = {grid["panel"]["source_kind"]: grid for grid in body["treatment_grids"]}
    lines = {line["panel_id"]: line for line in body["treatment_series"]}
    assay, channel = grids["assay"], grids["timeseries"]
    line = lines[assay["panel_id"]]
    assert assay["times"] == [0, 4, 6, 8, 12]
    assert _point(assay, line, 4) == pytest.approx((2, 2.3861, 0.2271, 2.2255, 2.5467), abs=0.0001)
    assert _point(assay, line, 6) == pytest.approx((2, 3.4547, 0.1904, 3.3201, 3.5893), abs=0.0001)
    assert channel["times"] == [0, 6, 12]
    assert _point(channel, lines[channel["panel_id"]], 6) == (2, 20, 0, 20, 20)
    assert "series" not in body and "assay_series" not in body
    with_members = comparison_body(
        compare_treatment_cohort(client, run_ids, metrics=["glucose"], include_members=True)
    )
    assert with_members["treatment_summaries"] == body["treatment_summaries"]
    assert with_members["treatment_series"] == body["treatment_series"]
    assert with_members["fingerprint"] != body["fingerprint"]
    assert {item["run_id"]: item["times"] for item in with_members["series"]} == {
        run_id: [0, 6, 12] for run_id in run_ids
    }
    assert {item["run_id"]: item["times"] for item in with_members["assay_series"]} == {
        run_ids[0]: [0, 4, 8, 12],
        run_ids[1]: [0, 6, 12],
    }


@pytest.mark.reference
def test_all_bad_assay_acquisition_does_not_exclude_its_run(client, assay_auth):
    client.headers["Authorization"] = assay_auth
    first, second = create_run("Two assays"), create_run("One assay")
    plan_treatment_cohort(client, [first, second], ["1", "1"])
    _upload_assays(
        client, assay_auth, first, "A,,0,glucose,10,g/L,good\nB,,1,glucose,12,g/L,good\n"
    )
    _upload_assays(
        client, assay_auth, first, "C,,0,glucose,100,g/L,bad\nD,,1,glucose,120,g/L,bad\n"
    )
    _upload_assays(
        client, assay_auth, second, "E,,0,glucose,20,g/L,good\nF,,1,glucose,22,g/L,good\n"
    )

    sparse = comparison_body(
        compare_treatment_cohort(client, [first, second], metrics=["glucose"], group_by="run")
    )
    [excluded] = sparse["quality_exclusions"]
    plotted = next(series for series in sparse["assay_series"] if series["run_id"] == first)
    assert excluded["descriptor"]["acquisition"]["id"] != plotted["descriptor"]["acquisition"]["id"]
    at_times = [{"metric_code": "glucose", "requested_hours": 0}]
    body = comparison_body(
        compare_treatment_cohort(client, [first, second], metrics=["glucose"], at_times=at_times)
    )
    [grid], [line] = body["treatment_grids"], body["treatment_series"]
    assert grid["times"] == [0, 1]
    assert line["run_ids"] == [first, second]
    assert line["excluded_runs"] == []
    assert line["n"] == [2, 2]
    assert line["mean"] == [15, 17]
    [at_time] = body["at_time_results"]
    assert (at_time["n"], at_time["mean"], at_time["excluded_runs"]) == (2, 15, [])

    with_bad = comparison_body(
        compare_treatment_cohort(
            client,
            [first, second],
            metrics=["glucose"],
            at_times=at_times,
            quality=["good", "suspect", "bad"],
        )
    )
    [line], [at_time] = with_bad["treatment_series"], with_bad["at_time_results"]
    for result in (line, at_time):
        assert result["excluded_runs"] == [{"run_id": first, "reason": "multiple_series"}]
    assert (at_time["n"], at_time["mean"]) == (1, 20)


@pytest.mark.parametrize(
    ("anchored", "second_sample", "missing_reason", "excluded_reason"),
    [
        (None, {"sample_time_hours": 4}, None, None),
        (None, {"sample_ts_utc": CLOCK}, "missing_relative_time", "no_readings"),
        ("both", {"sample_ts_utc": CLOCK}, None, None),
        ("both", {"sample_time_hours": 4}, "missing_absolute_timestamps", "no_readings"),
        ("eligible_only", {"sample_ts_utc": CLOCK}, "missing_anchor", "no_anchor"),
    ],
)
def test_treatment_statistics_leave_out_excluded_assay_series(
    client, assay_auth, subtests, anchored, second_sample, missing_reason, excluded_reason
):
    client.headers["Authorization"] = assay_auth
    eligible, other = create_run("Eligible assay"), create_run("Other assay")
    plan_treatment_cohort(client, [eligible, other], ["1", "1"])
    first_sample = {"sample_ts_utc": CLOCK} if anchored else {"sample_time_hours": 2}
    for run_id, value, samples in (
        (eligible, 6, [first_sample]),
        (other, 2, [first_sample, second_sample]),
    ):
        for index, fields in enumerate(samples):
            sample_id = manual_sample(
                client, client.headers, run_id, sample_code=f"S-{index}", **fields
            )
            manual_result(
                client,
                client.headers,
                sample_id,
                measurement_type_code="glucose",
                unit_symbol="g/L",
                value_numeric=value,
            )
    if anchored:
        with SessionLocal() as db:
            for run_id in [eligible, other] if anchored == "both" else [eligible]:
                db.add(
                    RunEvent(
                        run_id=UUID(run_id),
                        event_type="Induction",
                        event_kind="induction",
                        event_ts_utc=datetime.fromisoformat(CLOCK) - timedelta(hours=2),
                    )
                )
            db.commit()

    for include_members in (False, True):
        with subtests.test(include_members=include_members):
            body = comparison_body(
                compare_treatment_cohort(
                    client,
                    [eligible, other],
                    metrics=["glucose"],
                    event_anchor_kind="induction" if anchored else None,
                    include_members=include_members,
                )
            )
            [grid], [line] = body["treatment_grids"], body["treatment_series"]
            [summary] = body["treatment_summaries"]
            assert [item["reason"] for item in body["missing_series"]] == (
                [missing_reason] if missing_reason else []
            )
            if missing_reason is None:
                assert _point(grid, line, 2) == pytest.approx((2, 4, sqrt(8), 2, 6))
                assert (line["run_ids"], line["excluded_runs"]) == ([eligible, other], [])
            else:
                assert grid["times"] == [2]
                assert _point(grid, line, 2) == (1, 6, None, None, None)
                assert line["run_ids"] == [eligible]
                assert line["excluded_runs"] == [{"run_id": other, "reason": excluded_reason}]
            mean = summary["mean"]
            assert (mean["n"], mean["mean"]) == ((1, 6) if missing_reason else (2, 4))


def test_excluded_assay_series_does_not_hide_its_runs_eligible_series(client, assay_auth):
    client.headers["Authorization"] = assay_auth
    run_id = create_run("Uploaded and manual assays")
    plan_treatment_cohort(client, [run_id], ["1"])
    _upload_assays(client, assay_auth, run_id, "A,,2,glucose,6,g/L,good\n")
    for code, fields in (
        ("hours", {"sample_time_hours": 2}),
        ("clock", {"sample_ts_utc": CLOCK}),
    ):
        sample_id = manual_sample(client, client.headers, run_id, sample_code=code, **fields)
        manual_result(
            client,
            client.headers,
            sample_id,
            measurement_type_code="glucose",
            unit_symbol="g/L",
            value_numeric=2,
        )

    body = comparison_body(
        compare_treatment_cohort(
            client,
            [run_id],
            metrics=["glucose"],
            at_times=[{"metric_code": "glucose", "requested_hours": 2}],
        )
    )
    [grid], [line] = body["treatment_grids"], body["treatment_series"]
    assert [item["reason"] for item in body["missing_series"]] == ["missing_relative_time"]
    assert _point(grid, line, 2) == (1, 6, None, None, None)
    assert (line["run_ids"], line["excluded_runs"]) == ([run_id], [])
    [at_time] = body["at_time_results"]
    assert (at_time["n"], at_time["mean"], at_time["excluded_runs"]) == (1, 6, [])


def test_selected_bad_assay_without_a_time_leaves_out_the_line_and_the_cell(
    client, assay_auth, subtests
):
    client.headers["Authorization"] = assay_auth
    run_id = create_run("Untimed bad assay")
    plan_treatment_cohort(client, [run_id], ["1"])
    for quality, fields in (
        ("good", {"sample_time_hours": 2}),
        ("bad", {"sample_ts_utc": CLOCK}),
    ):
        sample_id = manual_sample(client, client.headers, run_id, sample_code=quality, **fields)
        manual_result(
            client,
            client.headers,
            sample_id,
            measurement_type_code="glucose",
            unit_symbol="g/L",
            value_numeric=6,
            quality=quality,
        )

    for bad_selected in (False, True):
        with subtests.test(bad_selected=bad_selected):
            body = comparison_body(
                compare_treatment_cohort(
                    client,
                    [run_id],
                    metrics=["glucose"],
                    quality=["good", "bad"] if bad_selected else ["good"],
                    at_times=[{"metric_code": "glucose", "requested_hours": 2}],
                )
            )
            [line], [at_time] = body["treatment_series"], body["at_time_results"]
            if bad_selected:
                assert line["excluded_runs"] == [{"run_id": run_id, "reason": "no_readings"}]
                assert at_time["excluded_runs"] == [
                    {"run_id": run_id, "reason": "missing_relative_time"}
                ]
                assert at_time["n"] == 0
            else:
                assert (line["n"], line["mean"]) == ([1], [6])
                assert (at_time["n"], at_time["mean"]) == (1, 6)


def test_assay_union_over_budget_uses_regular_grid_with_censored_breaks(client, assay_auth):
    client.headers["Authorization"] = assay_auth
    run_id = create_run("Censored sample")
    plan_treatment_cohort(client, [run_id], ["1"])
    _upload_assays(
        client,
        assay_auth,
        run_id,
        "".join(f"S-{h},,{h},glucose,{h + 1},g/L,good\n" for h in range(20)),
    )
    with SessionLocal() as db:
        result = db.scalar(
            select(AssayResult).where(
                AssayResult.run_id == UUID(run_id),
                AssayResult.value_numeric == 7,
            )
        )
        assert result is not None
        result.censoring = "left"
        db.commit()
    body = comparison_body(
        compare_treatment_cohort(client, [run_id], metrics=["glucose"], max_points_per_series=10)
    )
    [grid], [line] = body["treatment_grids"], body["treatment_series"]
    assert grid["times"] == [0, 3, 6, 9, 12, 15, 18]
    assert line["n"] == [1, 1, 0, 1, 1, 1, 1]
    assert line["mean"] == [1, 4, None, 10, 13, 16, 19]
