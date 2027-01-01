from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.db.rate_activation import activate_rates
from app.models.domain import AssayResult, Run
from app.services.run_temporal_boundaries import declare_run_origin
from app.workers.response_control import QUANTITY_KIND
from tests.balance_response_fixtures import _ASSAY, _assays, _review_metrics
from tests.layout_profile_fixtures import HOURS, profile, timestamp, value
from tests.response_fixtures import claim_response, run_claimed
from tests.retained_balance_fixtures import _activate, _online, _upload
from tests.retained_balance_fixtures import lab as lab
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture

pytestmark = pytest.mark.integration


def test_an_unspecified_assay_method_cannot_select_rows_of_another_method(lab):
    _assays(lab, "A,0,1\nB,1,2\nC,2,8\n", "glucose")
    with Session(lab.fixture.engine) as db, db.begin():
        rows = db.scalars(select(AssayResult).where(AssayResult.run_id == lab.run)).all()
        assert len({row.acquisition_id for row in rows}) == 1
        db.execute(update(AssayResult).where(AssayResult.id == rows[0].id).values(method="HPLC"))
    _activate(lab)
    response = lab.client.get(lab.url + "/quantities/inputs")
    assert response.status_code == 200, response.text
    assert [
        (item["assay_method"], item["reading_count"]) for item in response.json()["series"]
    ] == [("HPLC", 1)]
    selected = response.json()["series"][0]
    spec = {
        "input": {
            "metric_id": selected["metric_id"],
            "source_kind": "assay_results",
            "acquisition_selection": {
                "policy": "explicit_per_run:v1",
                "bindings": [
                    {"run_id": str(lab.run), "acquisition_id": selected["acquisition"]["id"]}
                ],
            },
        },
        "output": {"unit_id": selected["unit_id"]},
        "calculation": {"method": "last:v1"},
    }
    refused = lab.client.post(lab.url + "/quantities/preview", json=spec)
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["code"] == "ambiguous_assay_method"


def test_substrate_is_not_a_harvest_titer_and_limit_marks_the_final_time(lab):
    _assays(lab, "A,0,8.2\nB,4,<0.1\n", "glucose")
    _activate(lab)
    path = lab.url + "/quantities"
    reply = lab.client.get(path + "/inputs")
    assert reply.status_code == 200, reply.text
    (item,) = reply.json()["series"]
    assert item["reading_count"] == 2
    assert item["limits"] == [[4, 0.1, "left"]]
    assert not item["harvest_titer"]
    template = reply.json()["harvest_titer"]
    spec = {
        "input": {
            "source_kind": "assay_results",
            "metric_id": item["metric_id"],
            "titer_basis": "concentration",
        },
        "selection": {"window": template["window"]},
        "calculation": {
            "method": "event_value:v1",
            "parameters": {
                "selection": "prior",
                "tolerance_rule": template["tolerance_rule"],
                "tolerance_hours": item["event_tolerance_hours"],
            },
        },
        "output": {"unit_id": item["unit_id"]},
    }
    refused = lab.client.post(path + "/preview", json=spec)
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["code"] == "response_quantity_mismatch"


def test_saved_plot_spans_all_pages_and_preserves_a_limit(lab, guarded_database):
    rows = "".join(f"S{i},{i},1\n" for i in range(202))
    _assays(lab, rows + "Final,202,<0.1\n", "glucose")
    _activate(lab)
    path = lab.url + "/quantities"
    metric, unit = lab.metrics["glucose"]
    spec = {
        "input": {"source_kind": "assay_results", "metric_id": str(metric)},
        "output": {"unit_id": str(unit)},
        "calculation": {"method": "last:v1"},
    }
    preview = lab.client.post(path + "/preview", json=spec)
    assert preview.status_code == 200, preview.text
    declared = lab.client.post(
        path,
        json={
            "name": "Last measured",
            "action": "declare",
            "spec": spec,
            "review": preview.json()["review"],
        },
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert declared.status_code == 200, declared.text
    claim = claim_response(lab.fixture.engine, QUANTITY_KIND)
    assert (
        run_claimed(
            claim, database_url=guarded_database.database_url, storage_root=lab.fixture.root
        )
        is None
    )
    analysis = lab.client.get(path).json()[0]["published"]["analysis_run_id"]
    page = lab.client.get(path + "/readings", params={"analysis_id": analysis}).json()
    assert len(page["readings"]) == 200
    (plot,) = page["plots"]
    assert plot["reading_count"] == 203
    assert plot["points"][-1] == [201, 1]
    assert plot["limits"] == [[202, 0.1, "left"]]
    end = lab.client.get(path + "/readings", params={"analysis_id": analysis, "offset": 200}).json()
    assert len(end["readings"]) == 3
    (limit,) = [r for r in page["readings"] + end["readings"] if r["time_hours"] == 202]
    assert (limit["censoring"], limit["value"]) == ("left", 0.1)


def test_growth_search_uses_only_the_approved_source_units(lab):
    _review_metrics(lab, dry_cell_weight="g/L")
    _upload(
        lab,
        "biomass.csv",
        _ASSAY
        + "S0,0,dry_cell_weight,1,g/L,DCW,I1\n"
        + "S1,1,dry_cell_weight,2,g/L,DCW,I1\n"
        + "S2,2,dry_cell_weight,4,g/L,DCW,I1\n"
        + "S3,3,dry_cell_weight,8000,mg/L,DCW,I1\n",
    )
    _activate(lab)
    response = lab.client.get(lab.url + "/quantities/inputs")
    assert response.status_code == 200, response.text
    (biomass,) = response.json()["series"]
    assert biomass["points"] == [[0, 1], [1, 2], [2, 4]]
    assert biomass["suggested"] == {"kind": "interval", "start_hours": 0, "end_hours": 2}


def test_picker_keeps_channels_and_assays_with_timed_missing_readings(lab):
    _online(
        lab,
        "probe.csv",
        "0,1,1\n1,bad,2\n2,4,3\n3,8,4\n",
        {"Volume (L)": ("vessel_volume", "L"), "Weight (g)": ("vessel_weight", "g")},
    )
    _assays(lab, "A,0,1,2\nB,1,n.d.,3\nC,2,4,4\n", "glucose", "lactate_conc")
    _activate(lab)
    reply = lab.client.get(lab.url + "/quantities/inputs")
    assert reply.status_code == 200, reply.text
    assert {row["metric_id"] for row in reply.json()["series"]} == {
        str(lab.metrics["vessel_volume"][0]),
        str(lab.metrics["vessel_weight"][0]),
        str(lab.metrics["glucose"][0]),
        str(lab.metrics["lactate_conc"][0]),
    }


@pytest.mark.reference
@pytest.mark.parametrize(
    ("prefix", "middle", "skipped"),
    [
        ("", "", 0),
        ("3,#VALUE!\n", "", 0),
        ("2,10\n,9\n4,5\n", "", 0),
        ("3,10\n,9\n", "", 0),
        ("after", "", 0),
        ("", "6.5,err\n", 1),
        ("", "6.5,n.d.\n", 1),
        ("", "6.5,<0.05\n", 1),
        ("", ",3\n", None),
    ],
)
def test_ingested_growth_windows_use_only_local_gaps(lab, prefix, middle, skipped):
    _review_metrics(lab, od_600="AU")
    _activate(lab)
    with Session(lab.fixture.engine) as db, db.begin():
        activate_rates(
            db,
            actor="Operator",
            reviewer="Reviewer",
            reviewed_at=datetime(2026, 10, 14, tzinfo=UTC),
        )
    layout = profile(["Time (h)", "OD 600 (AU)"], [HOURS, value()])
    after = prefix == "after"
    data = f"Time (h),OD 600 (AU)\n{'' if after else prefix}5,1\n6,2\n{middle}7,4\n8,8\n9,16\n"
    if after:
        data += ",22\n11,4\n"
    _upload(lab, "od.csv", data, file_kind="timeseries", layout=layout)
    path = lab.url + "/quantities"
    reply = lab.client.get(path + "/inputs")
    assert reply.status_code == 200, reply.text
    (item,) = reply.json()["series"]
    window = {"kind": "interval", "start_hours": 5, "end_hours": 9}
    assert item["suggested"] == (window if skipped is not None else None)
    rate = item["log_rate"]
    spec = {
        "input": {"metric_id": item["metric_id"], "source_kind": "measurements"},
        "selection": {"window": window},
        "calculation": {
            "method": "rate:v1",
            "parameters": {"fit": "log_linear", "input_basis": rate["input_basis"]},
        },
        "output": {"unit_id": rate["output_unit_id"]},
    }
    response = lab.client.post(path + "/preview", json=spec)
    assert response.status_code == 200, response.text
    result = response.json()["value"]["result"]
    if skipped is None:
        assert item["clock_gap"]
        assert result["value"] is None
        assert response.json()["value"]["resolver_exclusions"]["import_gap"] == 5
    else:
        assert result["value"] == pytest.approx(0.6931471805599453)
        assert result["accounting"]["missing_value"] == skipped
    if prefix.startswith("3,#VALUE!"):
        summary = lab.client.get(
            "/api/runs/summary", params={"ids": str(lab.run), "columns": "metric:od_600:max"}
        )
        (peak,) = summary.json()["runs"][0]["metrics"]
        assert (peak["value"], peak["skipped_readings"]) == (16, 1)


@pytest.mark.parametrize(
    ("first", "last", "expected"),
    [("n.d.", "7.4", 7.4), ("<0.05", "7.4", 7.4), ("BDL", "7.4", 7.4), ("2", "n.d.", None)],
)
def test_final_assay_uses_the_sample_at_72_hours(lab, first, last, expected):
    _assays(lab, f"A,0,{first}\nB,72,{last}\n", "glucose")
    _activate(lab)
    metric, unit = lab.metrics["glucose"]
    spec = {
        "input": {"source_kind": "assay_results", "metric_id": str(metric)},
        "output": {"unit_id": str(unit)},
        "calculation": {"method": "last:v1"},
    }
    response = lab.client.post(lab.url + "/quantities/preview", json=spec)
    assert response.status_code == 200, response.text
    result = response.json()["value"]["result"]
    assert (result["value"], result["time_hours"]) == (expected, 72)
    if expected is None:
        assert result["reason"] == "assay_not_detected"


@pytest.mark.parametrize("absolute", [True, False])
def test_a_clock_gap_follows_its_own_time_frame_when_the_origin_changes(lab, absolute):
    _review_metrics(lab, od_600="AU")
    _activate(lab)
    clock = "Timestamp" if absolute else "Time (h)"
    layout = profile([clock, "OD 600 (AU)"], [timestamp() if absolute else HOURS, value()])
    rows = [(0, 5), (1, 6), (None, 8), (3, 7), (4, 9), (6, 10), (8, 11)]

    def stamp(hour):
        if hour is None:
            return ""
        return f"2026-01-01T{hour:02}:00Z" if absolute else str(hour)

    data = f"{clock},OD 600 (AU)\n" + "".join(f"{stamp(h)},{v}\n" for h, v in rows)
    _upload(lab, "origin.csv", data, file_kind="timeseries", layout=layout)
    with Session(lab.fixture.engine) as db, db.begin():
        declare_run_origin(db, db.get_one(Run, lab.run), datetime(2025, 12, 31, 19, tzinfo=UTC))

    metric, unit = lab.metrics["od_600"]
    spec = {
        "input": {"metric_id": str(metric), "source_kind": "measurements"},
        "selection": {"window": {"kind": "interval", "start_hours": 5, "end_hours": 9}},
        "calculation": {"method": "last:v1"},
        "output": {"unit_id": str(unit)},
    }
    reply = lab.client.post(lab.url + "/quantities/preview", json=spec)
    assert reply.status_code == 200, reply.text
    preview = reply.json()["value"]
    if absolute:
        assert preview["result"]["value"] is None
        assert preview["resolver_exclusions"]["import_gap"] == 6
    else:
        assert preview["result"]["value"] == 11


@pytest.mark.parametrize("token", ["n.d.", "<0.05", "#N/A", "probe off", ""])
def test_unread_channel_endpoint_never_rolls_back_to_an_earlier_number(lab, token):
    _review_metrics(lab, od_600="AU")
    _activate(lab)
    layout = profile(["Time (h)", "OD 600 (AU)"], [HOURS, value()])
    _upload(
        lab,
        "end.csv",
        f"Time (h),OD 600 (AU)\n0,1\n70,7.4\n72,{token}\n",
        file_kind="timeseries",
        layout=layout,
    )
    metric, unit = lab.metrics["od_600"]
    spec = {
        "input": {"metric_id": str(metric), "source_kind": "measurements"},
        "output": {"unit_id": str(unit)},
        "calculation": {"method": "last:v1"},
    }
    expected = None if token else 7.4
    response = lab.client.post(lab.url + "/quantities/preview", json=spec)
    assert response.status_code == 200, response.text
    result = response.json()["value"]["result"]
    assert result["value"] == expected
    if token:
        assert (result["time_hours"], result["reason"]) == (72, "endpoint_unreadable")
    summary = lab.client.get(
        "/api/runs/summary", params={"ids": str(lab.run), "columns": "metric:od_600:last"}
    )
    (reported,) = summary.json()["runs"][0]["metrics"]
    assert reported["value"] == expected
    comparison = lab.client.post(
        "/api/runs/compare",
        json={
            "run_ids": [str(lab.run)],
            "series_representation": "acquisition-v2",
            "event_anchor_kind": None,
            "metrics": ["od_600"],
            "at_times": [{"metric_code": "od_600", "requested_hours": 72}],
        },
    )
    assert comparison.status_code == 200, comparison.text
    body = comparison.json()
    assert body["series"][0]["summary"]["last"] == expected
    if token:
        assert body["at_time_results"][0]["value"] is None
        assert body["at_time_results"][0]["observation_hours"] == 72


@pytest.mark.parametrize("last", ["n.d.", "#N/A", "<0.05"])
def test_an_unread_sample_wins_over_an_earlier_measurement_in_tolerance(lab, last):
    _assays(lab, f"A,69,5\nB,72,{last}\n", "glucose")
    reply = lab.client.post(
        "/api/runs/compare",
        json={
            "run_ids": [str(lab.run)],
            "series_representation": "acquisition-v2",
            "at_times": [{"metric_code": "glucose", "requested_hours": 72}],
        },
    )
    assert reply.status_code == 200, reply.text
    (found,) = reply.json()["at_time_results"]
    assert (found["value"], found["reason"], found["observation_hours"]) == (None, "no_value", 72)


def test_only_limits_inside_an_assay_rate_window_count_as_skipped(lab):
    _review_metrics(lab, dry_cell_weight="g/L")
    _assays(lab, "A,3,n.d.\nB,5,1\nC,6,2\nD,6.5,<0.05\nE,7,4\nF,8,8\nG,9,16\n", "dry_cell_weight")
    _activate(lab)
    with Session(lab.fixture.engine) as db, db.begin():
        activate_rates(
            db,
            actor="Operator",
            reviewer="Reviewer",
            reviewed_at=datetime(2026, 10, 14, tzinfo=UTC),
        )
    path = lab.url + "/quantities"
    (item,) = lab.client.get(path + "/inputs").json()["series"]
    rate = item["log_rate"]
    spec = {
        "input": {"metric_id": item["metric_id"], "source_kind": "assay_results"},
        "selection": {"window": {"kind": "interval", "start_hours": 5, "end_hours": 9}},
        "calculation": {
            "method": "rate:v1",
            "parameters": {"fit": "log_linear", "input_basis": rate["input_basis"]},
        },
        "output": {"unit_id": rate["output_unit_id"]},
    }
    response = lab.client.post(path + "/preview", json=spec)
    assert response.status_code == 200, response.text
    counts = response.json()["value"]["result"]["accounting"]
    assert (counts["missing_value"], counts["outside_window"], counts["included"]) == (1, 1, 5)


def test_gap_on_an_unapproved_source_cannot_make_a_clean_acquisition_ambiguous(lab):
    _review_metrics(lab, dry_cell_weight="g/L")
    _online(lab, "clean.csv", "0,1\n1,2\n2,3\n", {"Biomass (g/L)": ("dry_cell_weight", "g/L")})
    _online(
        lab,
        "bad clock.csv",
        "0,1000\n,2000\n2,4000\n",
        {"Biomass (mg/L)": ("dry_cell_weight", "mg/L")},
    )
    _activate(lab)
    metric, unit = lab.metrics["dry_cell_weight"]
    spec = {
        "input": {"source_kind": "measurements", "metric_id": str(metric)},
        "output": {"unit_id": str(unit)},
        "calculation": {"method": "last:v1"},
    }
    reply = lab.client.post(lab.url + "/quantities/preview", json=spec)
    assert reply.status_code == 200, reply.text
    assert reply.json()["value"]["result"]["value"] == 3
