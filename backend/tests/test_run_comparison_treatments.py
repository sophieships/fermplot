"""Treatment comparison admission, interpolation, and statistics on the API."""

from datetime import timedelta
from math import exp, sqrt
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.database import SessionLocal
from app.models.domain import AssayResult, MeasurementType, Run, RunEvent
from tests.planning_fixtures import _binding_command, _create, _design_edit, _execution_rows
from tests.planning_fixtures import planning as planning
from tests.scientific_query_fixtures import (
    ANCHOR,
    BASE_TS,
    METRIC_CODE,
    _metric_type,
    compare_cohort,
)
from tests.scientific_read_fixtures import curated_measurement, establish_scientific_read_fixture
from tests.test_run_comparison_assays import _upload_assays
from tests.test_run_comparison_assays import assay_auth as assay_auth
from tests.unit_resolution_support import create_run, ingest

pytestmark = pytest.mark.integration


def _plan(client, run_ids, levels):
    response = _create(client)
    assert response.status_code == 201, response.text
    experiment = response.json()["result"]["id"]
    edits = {
        "factors": {
            "factors": [
                {"name": "Setpoint", "kind": "numeric", "position": 1, "dimensionless": True}
            ]
        },
        "design-units": {
            "units": [
                {
                    "label": f"Unit {i}",
                    "position": i,
                    "block_label": f"Week {i}",
                    "sample_role": "treatment",
                }
                for i in range(1, len(run_ids) + 1)
            ]
        },
    }
    for path, body in edits.items():
        response = _design_edit(client, experiment, path, body)
        assert response.status_code == 200, response.text
    [factor] = client.get(f"/api/experiments/{experiment}/factors").json()["factors"]
    units = client.get(f"/api/experiments/{experiment}/design-units").json()["units"]
    response = _design_edit(
        client,
        experiment,
        "conditions",
        {
            "assignments": [
                {
                    "unit_id": unit["id"],
                    "factor_id": factor["id"],
                    "kind": "planned",
                    "value_numeric": level,
                }
                for unit, level in zip(units, levels, strict=True)
            ]
        },
    )
    assert response.status_code == 200, response.text
    response = _binding_command(
        client,
        experiment,
        {
            "bindings": [
                {"unit_id": unit["id"], "run_id": run_id}
                for unit, run_id in zip(units, run_ids, strict=True)
            ]
        },
    )
    assert response.status_code == 200, response.text
    return experiment, factor, units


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
            db.add(reading)
        establish_scientific_read_fixture(db, run_ids=[run.id], new_acquisition=new_acquisition)
        db.commit()


def _compare(client, run_ids, **changes):
    return compare_cohort(
        client,
        run_ids,
        **{
            "group_by": "treatment",
            "event_anchor_kind": None,
            **changes,
        },
    )


def _body(response):
    assert response.status_code == 200, response.text
    return response.json()


def _point(grid, line, hour):
    index = grid["times"].index(hour)
    return tuple(line[key][index] for key in ("n", "mean", "sd", "min", "max"))


@pytest.mark.core
def test_three_replicates_report_sample_spread_and_t_interval(planning):
    client, engine, _ = planning
    run_ids = _execution_rows(engine, statuses=("completed",) * 3)
    _plan(client, run_ids, ["1"] * 3)
    for run_id, value in zip(run_ids, [4.1, 4.5, 3.7], strict=True):
        _channel(engine, run_id, [(0, value, "good")])

    body = _body(_compare(client, run_ids))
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


@pytest.mark.core
def test_default_and_explicit_run_mode_have_the_same_sparse_wire_response(planning):
    client, engine, _ = planning
    [run_id] = _execution_rows(engine)
    experiment, factor, units = _plan(client, [run_id], ["1"])
    _channel(engine, run_id, [(0, 2.0, "good"), (2, 6.0, "good")])
    default = compare_cohort(client, [run_id], event_anchor_kind=None)
    by_run = _compare(client, [run_id], group_by="run")
    body = _body(default)
    assert default.content == by_run.content
    assert body["alignment"] == {
        "mode": "relative",
        "x_field": "times",
        "sparse": True,
        "interpolation": "none",
    }
    assert "group_by" not in body["request"]
    assert not {"treatments", "treatment_grids", "treatment_series", "t_quantiles"} & body.keys()
    [series] = body["series"]
    assert (series["times"], series["values"]) == ([0.0, 2.0], [2.0, 6.0])

    treatment = _body(_compare(client, [run_id]))
    assert body["fingerprint"] != treatment["fingerprint"]
    [grid], [line] = treatment["treatment_grids"], treatment["treatment_series"]
    assert _point(grid, line, 0) == (1, 2, None, None, None)
    assert treatment["t_quantiles"] == {}
    assert treatment["series"] == []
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
    assert _body(_compare(client, [run_id]))["fingerprint"] != treatment["fingerprint"]
    assert compare_cohort(client, [run_id], event_anchor_kind=None).content == default.content


def test_cohort_size_drops_only_after_a_run_ends_or_on_its_missing_panel(planning):
    client, engine, _ = planning
    run_ids = _execution_rows(engine, statuses=("completed",) * 3)
    _plan(client, run_ids, ["1"] * 3)
    readings = [[(96, 4), (120, 5)], [(96, 4.4), (120, 5.4)], [(96, 3)]]
    for run_id, points in zip(run_ids, readings, strict=True):
        _channel(engine, run_id, [(hour, value, "good") for hour, value in points])
    for run_id in run_ids[:2]:
        _channel(engine, run_id, [(96, 5, "good")], code="ph")
    body = _body(_compare(client, run_ids, metrics=[METRIC_CODE, "ph"]))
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
    _plan(client, [first, second], ["1", "1"])
    end = 8 if break_kind == "long_gap" else 4
    gaps = [(0, 10, "good"), (1, 11, "good"), (end - 1, 13, "good"), (end, 14, "good")]
    if break_kind == "unavailable":
        gaps.append((2, None, "good"))
    elif break_kind == "excluded_quality":
        gaps.append((2, 12, "bad"))
    _channel(engine, first, gaps)
    _channel(engine, second, [(hour, 30, "good") for hour in range(end + 1)])
    body = _body(_compare(client, [first, second]))
    [grid], [line] = body["treatment_grids"], body["treatment_series"]
    assert grid["times"] == list(range(end + 1))
    assert _point(grid, line, 2) == (1, 30, None, None, None)
    assert _point(grid, line, end) == pytest.approx((2, 22, 11.3137085, 14, 30))


def test_panel_grid_is_shared_and_uses_full_resolution_channel_readings(planning):
    client, engine, _ = planning
    [first, second] = _execution_rows(engine, statuses=("completed",) * 2)
    _plan(client, [first, second], ["1", "2"])
    _channel(engine, first, [(h, {1: -10, 2: 10, 3: 2}.get(h, 0), "good") for h in range(20)])
    _channel(engine, second, [(h, 20, "good") for h in range(0, 20, 2)])
    run_body = _body(_compare(client, [first], group_by="run", max_points_per_series=10))
    assert 3 not in run_body["series"][0]["times"]
    body = _body(_compare(client, [first, second], max_points_per_series=10))
    [grid] = body["treatment_grids"]
    a, b = body["treatment_series"]
    assert a["panel_id"] == b["panel_id"] == grid["panel_id"]
    assert grid["times"] == [0, 3, 6, 9, 12, 15, 18]
    assert _point(grid, a, 3) == (1, 2, None, None, None)
    assert _point(grid, b, 3) == (1, 20, None, None, None)


def test_all_bad_channel_acquisition_does_not_exclude_its_run(planning):
    client, engine, _ = planning
    first, second = _execution_rows(engine, statuses=("completed",) * 2)
    _plan(client, [first, second], ["1", "1"])
    _channel(engine, first, [(0, 10, "good"), (1, 12, "good")])
    _channel(engine, first, [(0, 100, "bad"), (1, 120, "bad")], new_acquisition=True)
    _channel(engine, second, [(0, 20, "good"), (1, 22, "good")])

    sparse = _body(_compare(client, [first, second], group_by="run"))
    assert {item["run_id"]: item["values"] for item in sparse["series"]} == {
        first: [10, 12],
        second: [20, 22],
    }
    body = _body(_compare(client, [first, second]))
    [grid], [line] = body["treatment_grids"], body["treatment_series"]
    assert grid["times"] == [0, 1]
    assert line["run_ids"] == [first, second]
    assert line["excluded_runs"] == []
    assert line["n"] == [2, 2]
    assert line["mean"] == [15, 17]


def test_event_alignment_keeps_pre_anchor_times_and_reports_left_out_runs(planning):
    client, engine, _ = planning
    [first, second, third] = _execution_rows(engine, statuses=("completed",) * 3)
    _plan(client, [first, second, third], ["1"] * 3)
    _channel(engine, first, [(1, 2, "good"), (3, 4, "good")], anchor=3)
    _channel(engine, second, [(1, 10, "good")])
    _channel(engine, third, [(1, 30, "good")], anchor=3)
    _channel(engine, third, [(1, 40, "good")], new_acquisition=True, timestamped=True)
    body = _body(_compare(client, [first, second, third], event_anchor_kind=ANCHOR))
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
    _plan(client, run_ids, ["1", "1"])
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
    body = _body(_compare(client, run_ids, metrics=["glucose"]))
    grids = {grid["panel"]["source_kind"]: grid for grid in body["treatment_grids"]}
    lines = {line["panel_id"]: line for line in body["treatment_series"]}
    assay, channel = grids["assay"], grids["timeseries"]
    line = lines[assay["panel_id"]]
    assert assay["times"] == [0, 4, 6, 8, 12]
    assert _point(assay, line, 4) == pytest.approx((2, 2.3861, 0.2271, 2.2255, 2.5467), abs=0.0001)
    assert _point(assay, line, 6) == pytest.approx((2, 3.4547, 0.1904, 3.3201, 3.5893), abs=0.0001)
    assert channel["times"] == [0, 6, 12]
    assert _point(channel, lines[channel["panel_id"]], 6) == (2, 20, 0, 20, 20)


def test_all_bad_assay_acquisition_does_not_exclude_its_run(client, assay_auth):
    client.headers["Authorization"] = assay_auth
    first, second = create_run("Two assays"), create_run("One assay")
    _plan(client, [first, second], ["1", "1"])
    _upload_assays(
        client, assay_auth, first, "A,,0,glucose,10,g/L,good\nB,,1,glucose,12,g/L,good\n"
    )
    _upload_assays(
        client, assay_auth, first, "C,,0,glucose,100,g/L,bad\nD,,1,glucose,120,g/L,bad\n"
    )
    _upload_assays(
        client, assay_auth, second, "E,,0,glucose,20,g/L,good\nF,,1,glucose,22,g/L,good\n"
    )

    sparse = _body(_compare(client, [first, second], metrics=["glucose"], group_by="run"))
    [excluded] = sparse["quality_exclusions"]
    plotted = next(series for series in sparse["assay_series"] if series["run_id"] == first)
    assert excluded["descriptor"]["acquisition"]["id"] != plotted["descriptor"]["acquisition"]["id"]
    body = _body(_compare(client, [first, second], metrics=["glucose"]))
    [grid], [line] = body["treatment_grids"], body["treatment_series"]
    assert grid["times"] == [0, 1]
    assert line["run_ids"] == [first, second]
    assert line["excluded_runs"] == []
    assert line["n"] == [2, 2]
    assert line["mean"] == [15, 17]


def test_assay_union_over_budget_uses_regular_grid_with_censored_breaks(client, assay_auth):
    client.headers["Authorization"] = assay_auth
    run_id = create_run("Censored sample")
    _plan(client, [run_id], ["1"])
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
    body = _body(_compare(client, [run_id], metrics=["glucose"], max_points_per_series=10))
    [grid], [line] = body["treatment_grids"], body["treatment_series"]
    assert grid["times"] == [0, 3, 6, 9, 12, 15, 18]
    assert line["n"] == [1, 1, 0, 1, 1, 1, 1]
    assert line["mean"] == [1, 4, None, 10, 13, 16, 19]


def test_run_and_treatment_caps_and_absolute_refusal(planning):
    client, engine, _ = planning
    runs = _execution_rows(engine, statuses=("completed",) * 13)
    _plan(client, runs, [str(i) for i in range(13)])
    too_many_runs = _compare(client, [str(uuid4()) for _ in range(49)])
    too_many_treatments = _compare(client, runs)
    for response in (too_many_runs, too_many_treatments):
        assert response.status_code == 422, response.text
        detail = response.json()["detail"]
        assert (detail["code"], detail["max_runs"], detail["max_treatments"]) == (
            "comparison_treatment_cap",
            48,
            12,
        )
    assert _compare(client, runs, group_by="run").status_code == 422
    response = _compare(client, runs[:1], alignment="absolute")
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "comparison_treatment_alignment"


def test_current_references_are_admitted_and_unrelated_runs_are_refused(planning):
    client, engine, _ = planning
    [home] = _execution_rows(engine)
    experiment, _, _ = _plan(client, [home], ["1"])
    other = _create(client, key="other-experiment", name="Other experiment").json()["result"]["id"]
    reference, unrelated = _execution_rows(
        engine, statuses=("completed",) * 2, experiment_id=UUID(other)
    )
    response = _compare(client, [home, unrelated])
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "comparison_treatment_experiments"
    assert _compare(client, [home, str(uuid4())]).status_code == 404
    response = client.post(
        f"/api/experiments/{experiment}/reference-runs",
        headers={
            "Idempotency-Key": str(uuid4()),
            "If-Match": client.get(f"/api/experiments/{experiment}").headers["ETag"],
        },
        json={"run_id": reference, "label": "Current reference", "position": 1},
    )
    assert response.status_code == 200, response.text
    body = _body(_compare(client, [home, reference]))
    assert [(x["kind"], x["run_ids"]) for x in body["treatments"]] == [
        ("planned", [home]),
        ("reference_run", [reference]),
    ]
