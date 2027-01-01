"""Assay populations, sample identity and coordinate placement in Compare."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.db.seeds.runner import seed_development
from app.models.domain import AssayResult, ProcessPhase, Run, RunEvent, Sample, Unit
from app.services.scientific_eligibility import EVIDENCE_KEY
from tests.assay_upload_fixtures import _upload_assays
from tests.planning_fixtures import plan_treatment_cohort
from tests.scientific_query_fixtures import compare_cohort
from tests.scientific_query_fixtures import compare_env as compare_env
from tests.unit_resolution_support import (
    create_run,
    ingest,
    manual_result,
    manual_sample,
    prepare_ingest_env,
)
from tests.value_fidelity_oracle import decode_assay_groups

pytestmark = pytest.mark.integration


@pytest.fixture
def assay_auth(requires_postgres, jwt_session_mode, monkeypatch, tmp_path):
    return prepare_ingest_env(monkeypatch, tmp_path)


def _compare(client, auth, run_ids, **options):
    return compare_cohort(
        client,
        run_ids,
        headers={"Authorization": auth},
        **{"metrics": ["glucose"], "event_anchor_kind": None, **options},
    )


def test_compare_returns_assay_points_with_sample_identity(client, assay_auth):
    first = create_run("First assay run")
    second = create_run("Second assay run")
    _upload_assays(
        client,
        assay_auth,
        first,
        "S-2,,3,glucose,7,g/L,good\nS-1,First draw,1,glucose,2500,μg/L,good\n",
    )
    _upload_assays(client, assay_auth, second, "S-3,Other run,2,glucose,9,g/L,suspect\n")
    channel = ingest(
        client,
        assay_auth,
        "channel.csv",
        "Time (h),Glucose (g/L)\n0,10\n1,11\n2,12\n",
        first,
    )
    assert channel["status"] == "completed", channel
    with SessionLocal() as db:
        samples = {
            (str(run_id), code): str(sample_id)
            for run_id, code, sample_id in db.execute(
                select(Sample.run_id, Sample.sample_code, Sample.id)
            )
        }

    response = _compare(
        client,
        assay_auth,
        [first, second],
        at_times=[{"metric_code": "glucose", "requested_hours": 1}],
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    [one, two] = payload["assay_series"]
    assert [(item["run_id"], item["times"], item["values"]) for item in (one, two)] == [
        (first, [1.0, 3.0], [0.0025, 7.0]),
        (second, [2.0], [9.0]),
    ]
    assert one["unit"] == "g/L"
    assert one["sample_codes"] == ["S-1", "S-2"]
    assert one["sample_names"] == ["First draw", None]
    assert two["sample_codes"] == ["S-3"]
    assert two["sample_names"] == ["Other run"]
    for item in (one, two):
        ids = [samples[item["run_id"], code] for code in item["sample_codes"]]
        assert item["sample_ids"] == ids
        assert [
            (origin["kind"], origin["sample_id"]) for origin in item["observation_origins"]
        ] == [("assay_result", sample_id) for sample_id in ids]
        assert item["frame"] == "run_relative"
    [metric] = payload["metrics"]
    assert (metric["variable_name"], metric["units"], metric["run_ids"]) == (
        "glucose",
        ["g/L"],
        [first, second],
    )
    [readings] = payload["series"]
    assert readings["descriptor"]["acquisition"]["source_kind"] == "timeseries"
    assert readings["values"] == [10.0, 11.0, 12.0]
    assert [
        (cell["series_count"], cell["value"], cell["reason"]) for cell in payload["at_time_results"]
    ] == [(2, None, "multiple_series"), (1, 9.0, None)]


def test_assay_metric_remains_available_when_another_runs_assays_are_excluded(client, assay_auth):
    good = create_run("Good glucose assay")
    bad = create_run("Bad glucose assay")
    _upload_assays(client, assay_auth, good, "S-1,,1,glucose,2,g/L,good\n")
    _upload_assays(client, assay_auth, bad, "S-1,,1,glucose,8,g/L,bad\n")

    alone = _compare(client, assay_auth, [good], metrics=None)
    assert alone.status_code == 200, alone.text
    assert [metric["variable_name"] for metric in alone.json()["metrics"]] == ["glucose"]

    cohort = _compare(client, assay_auth, [good, bad], metrics=None)
    assert cohort.status_code == 200, cohort.text
    payload = cohort.json()
    assert [
        (item["run_id"], item["variable_name"], item["reason"])
        for item in payload["missing_series"]
    ] == [(bad, "glucose", "no_numeric_measurements")]
    assert [(metric["variable_name"], metric["run_ids"]) for metric in payload["metrics"]] == [
        ("glucose", [good])
    ]


def test_compare_assays_match_the_data_tab_population(client, assay_auth, subtests):
    run = create_run("Assay eligibility and quality")
    _upload_assays(
        client,
        assay_auth,
        run,
        "Good,,1,glucose,2,g/L,good\n"
        "Suspect,,2,glucose,4,g/L,suspect\n"
        "Bad,,3,glucose,8,g/L,bad\n"
        "Censored,,4,glucose,16,g/L,good\n"
        "Unconvertible,,5,glucose,32,g/L,good\n"
        "Missing,,6,glucose,64,g/L,good\n",
    )
    with SessionLocal() as db:
        results = {
            result.value_numeric: result
            for result in db.scalars(select(AssayResult).where(AssayResult.run_id == run))
        }
        results[16.0].censoring = "left"
        results[32.0].unit_id = db.scalar(select(Unit.id).where(Unit.symbol == "pH"))
        results[64.0].method = "pending"
        for result in (results[32.0], results[64.0]):
            result.canonical_unit_id = None
            result.canonical_value_numeric = None
        db.commit()

    quality = ["good", "suspect", "bad"]
    for diagnostic, values in ((False, [2.0, 4.0]), (True, [2.0, 4.0, 8.0])):
        with subtests.test(diagnostic=diagnostic):
            compare = _compare(
                client, assay_auth, [run], **({"quality": quality} if diagnostic else {})
            )
            data = client.get(
                f"/api/runs/{run}/data",
                headers={"Authorization": assay_auth},
                params={
                    "metrics": ["glucose"],
                    "series_representation": "acquisition-v2",
                    **({"quality": ",".join(quality)} if diagnostic else {}),
                },
            )
            assert compare.status_code == data.status_code == 200, (compare.text, data.text)
            payload = compare.json()
            [series] = payload["assay_series"]
            assert series["values"] == values
            eligible_data = decode_assay_groups(data.json()["assay_results"])
            assert sorted(
                (row["sample_id"], row["canonical_value_numeric"], row["quality"])
                for row in eligible_data
                if row["canonical_value_numeric"] is not None
            ) == sorted(
                zip(series["sample_ids"], series["values"], series["qualities"], strict=True)
            )
            assert [(item["quality"], item["count"]) for item in payload["quality_exclusions"]] == (
                [] if diagnostic else [("bad", 1)]
            )
            assert {
                item["ineligibility_reason"]: item["count"]
                for item in payload["eligibility_exclusions"]
            } == {"result_censored": 1, "unit_evidence_unreviewed": 1}
            assert [
                warning["code"]
                for warning in payload["warnings"]
                if warning["code"] == "non_numeric_skipped"
            ]
            assert series["summary"] == {
                "last": None,
                "min": 2.0,
                "max": 4.0,
                "mean": 3.0,
                "first_hours": 1,
                "last_hours": 2,
                "min_hours": 1,
                "max_hours": 2,
                "last_tie_count": 1,
            }
            [missing] = payload["missing_series"]
            assert missing["reason"] == "no_numeric_measurements"
            assert missing["descriptor"]["method"] == "pending"


@pytest.mark.parametrize("origin_kind", ["declared", "derived"])
def test_induction_alignment_places_hours_only_samples_from_the_origin(
    client, assay_auth, origin_kind
):
    run_id = create_run("Induction with a run origin")
    _upload_assays(client, assay_auth, run_id, "A,,4,glucose,2,g/L,good\nB,,8,glucose,5,g/L,good\n")
    origin = datetime(2026, 4, 2, 9, tzinfo=UTC)
    with SessionLocal() as db:
        run = db.get(Run, run_id)
        assert run is not None
        run.origin_ts_utc = origin
        run.origin_kind = origin_kind
        event = RunEvent(
            run_id=run.id,
            event_type="Induction",
            event_kind="induction",
            event_ts_utc=datetime(2026, 4, 2, 15, tzinfo=UTC),
        )
        db.add(event)
        db.commit()
        anchor_id = str(event.id)

    response = _compare(
        client,
        assay_auth,
        [run_id],
        event_anchor_kind="induction",
        at_times=[{"metric_code": "glucose", "requested_hours": 3}],
    )
    assert response.status_code == 200, response.text
    [cell] = response.json()["at_time_results"]
    assert (cell["value"], cell["observation_hours"], cell["distance_hours"], cell["reason"]) == (
        5.0,
        2.0,
        1.0,
        None,
    )
    [series] = response.json()["assay_series"]
    assert series["times"] == [-2.0, 2.0]
    assert series["source_time_hours"] == [4.0, 8.0]
    assert series["timestamps"] == ["2026-04-02T13:00:00Z", "2026-04-02T17:00:00Z"]
    assert series["frame"] == "anchor_relative"
    assert series["descriptor"]["view"]["anchor_event_id"] == anchor_id


def test_treatments_and_at_time_cells_place_hours_only_samples_alike(client, assay_auth):
    client.headers["Authorization"] = assay_auth
    first, second, unplaced = (create_run(name) for name in ("First", "Second", "No origin"))
    plan_treatment_cohort(client, [first, second, unplaced], ["1"] * 3)
    origin = datetime(2026, 4, 2, 9, tzinfo=UTC)
    for run_id, value in ((first, 2), (second, 4), (unplaced, 90)):
        _upload_assays(client, assay_auth, run_id, f"A,,8,glucose,{value},g/L,good\n")
    with SessionLocal() as db:
        for run_id in (first, second):
            run = db.get(Run, run_id)
            assert run is not None
            run.origin_ts_utc, run.origin_kind = origin, "declared"
        db.add_all(
            RunEvent(
                run_id=run_id,
                event_type="Induction",
                event_kind="induction",
                event_ts_utc=origin + timedelta(hours=6),
            )
            for run_id in (first, second, unplaced)
        )
        db.commit()

    options = {
        "event_anchor_kind": "induction",
        "at_times": [{"metric_code": "glucose", "requested_hours": 2}],
    }
    grouped = _compare(
        client, assay_auth, [first, second, unplaced], group_by="treatment", **options
    )
    assert grouped.status_code == 200, grouped.text
    [grid], [line] = grouped.json()["treatment_grids"], grouped.json()["treatment_series"]
    [pooled] = grouped.json()["at_time_results"]
    assert (grid["times"], line["n"], line["mean"]) == ([2.0], [2], [3.0])
    assert (pooled["n"], pooled["mean"]) == (2, 3.0)
    assert pooled["excluded_runs"] == [
        {"run_id": unplaced, "reason": "missing_absolute_timestamps"}
    ]

    per_run = _compare(client, assay_auth, [first, second, unplaced], **options)
    assert per_run.status_code == 200, per_run.text
    assert [
        (cell["value"], cell["observation_hours"], cell["reason"])
        for cell in per_run.json()["at_time_results"]
    ] == [(2.0, 2.0, None), (4.0, 2.0, None), (None, None, "missing_absolute_timestamps")]


@pytest.mark.parametrize(("has_origin", "hours"), [(False, 4), (True, 1e20)])
def test_induction_alignment_names_runs_whose_samples_have_no_instant(
    client, assay_auth, has_origin, hours
):
    run = create_run("Induction without a run origin")
    auth = {"Authorization": assay_auth}
    for sample in (
        {"sample_code": "hours", "sample_time_hours": hours},
        {"sample_code": "clock", "sample_ts_utc": "2026-04-02T15:00:00Z"},
    ):
        sample_id = manual_sample(client, auth, run, **sample)
        manual_result(
            client,
            auth,
            sample_id,
            measurement_type_code="glucose",
            unit_symbol="g/L",
            value_numeric=2,
        )
    with SessionLocal() as db:
        if has_origin:
            stored_run = db.get(Run, run)
            assert stored_run is not None
            stored_run.origin_ts_utc = datetime(2026, 4, 2, 9, tzinfo=UTC)
            stored_run.origin_kind = "declared"
        db.add(
            RunEvent(
                run_id=run,
                event_type="Induction",
                event_kind="induction",
                event_ts_utc=datetime(2026, 4, 2, 13, tzinfo=UTC),
            )
        )
        db.commit()

    response = _compare(
        client,
        assay_auth,
        [run],
        event_anchor_kind="induction",
        at_times=[{"metric_code": "glucose", "requested_hours": 2}],
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert "assay_series" not in payload
    [cell] = payload["at_time_results"]
    assert (cell["value"], cell["reason"]) == (None, "missing_absolute_timestamps")
    [missing] = payload["missing_series"]
    assert missing["reason"] == "missing_absolute_timestamps"
    assert missing["descriptor"]["acquisition"]["source_kind"] == "assay"
    [warning] = [
        item for item in payload["warnings"] if item["code"] == "missing_absolute_timestamps"
    ]
    assert warning["detail"] == {
        "run_id": run,
        "variable_name": "glucose",
        "event_anchor": "induction",
        "missing_point_count": 1,
        "acquisition_id": missing["descriptor"]["acquisition"]["id"],
    }

    strict = _compare(
        client, assay_auth, [run], event_anchor_kind="induction", compatibility_mode="strict"
    )
    assert strict.status_code == 422, strict.text
    assert strict.json()["detail"]["code"] == "comparison_incompatible"


def test_a_timestamp_only_sample_without_an_origin_is_missing_relative_time(client, assay_auth):
    run = create_run("Timestamp without elapsed time")
    auth = {"Authorization": assay_auth}
    sample = manual_sample(client, auth, run, sample_ts_utc="2026-04-02T13:00:00Z")
    result = manual_result(
        client, auth, sample, measurement_type_code="glucose", unit_symbol="g/L", value_numeric=3
    )

    response = _compare(
        client,
        assay_auth,
        [run],
        at_times=[{"metric_code": "glucose", "requested_hours": 2}],
    )
    assert response.status_code == 200, response.text
    [cell] = response.json()["at_time_results"]
    assert (cell["value"], cell["reason"]) == (None, "missing_relative_time")
    [missing] = response.json()["missing_series"]
    assert missing["reason"] == "missing_relative_time"
    assert missing["descriptor"]["acquisition"]["source_kind"] == "assay"
    strict = _compare(client, assay_auth, [run], compatibility_mode="strict")
    assert strict.status_code == 422, strict.text
    assert strict.json()["detail"]["code"] == "comparison_incompatible"
    [warning] = strict.json()["detail"]["warnings"]
    assert warning["code"] == "missing_relative_time"
    assert warning["detail"]["missing_point_count"] == 1

    absolute = _compare(client, assay_auth, [run], alignment="absolute")
    assert absolute.status_code == 200, absolute.text
    [series] = absolute.json()["assay_series"]
    assert series["frame"] == "absolute"
    assert series["times"] == [None]
    assert series["source_time_hours"] == [None]
    assert series["timestamps"] == ["2026-04-02T13:00:00Z"]
    assert series["observation_origins"] == [{"kind": "manual_entry", "entry_id": result}]
    assert series["summary"]["last"] == 3.0


def test_phase_filter_and_point_budget_apply_to_assay_series(client, assay_auth):
    run = create_run("Phase-filtered assay samples")
    _upload_assays(
        client,
        assay_auth,
        run,
        "".join(f"S-{hour},,{hour},glucose,{hour},g/L,good\n" for hour in range(20)),
    )
    with SessionLocal() as db:
        db.add(
            ProcessPhase(run_id=run, phase_type="production", start_time_hours=3, end_time_hours=15)
        )
        db.commit()

    response = _compare(
        client, assay_auth, [run], phase_filter="production", max_points_per_series=10
    )
    assert response.status_code == 200, response.text
    [series] = response.json()["assay_series"]
    assert len(series["values"]) == 10
    assert series["values"][0] == 3.0
    assert series["values"][-1] == 15.0
    assert series["original_point_count"] == 13
    assert series["downsampled"] is True
    assert series["summary"] == {
        "last": 15.0,
        "min": 3.0,
        "max": 15.0,
        "mean": 9.0,
        "first_hours": 3,
        "last_hours": 15,
        "min_hours": 3,
        "max_hours": 15,
        "last_tie_count": 1,
    }
    [warning] = [
        item for item in response.json()["warnings"] if item["code"] == "series_downsampled"
    ]
    assert (warning["detail"]["original_point_count"], warning["detail"]["point_count"]) == (13, 10)


COMPATIBILITY_CODES = {"unit_mismatch", "unsafe_conversion", "method_mismatch", "basis_mismatch"}


def _assay(client, auth, run_id, code, *, unit="g/L", method=None, quality="good"):
    """Upload one glucose assay whose canonical unit and method are the given ones."""
    _upload_assays(client, auth, run_id, f"{code},,1,glucose,2,g/L,{quality}\n")
    with SessionLocal() as db:
        result = db.scalars(
            select(AssayResult)
            .join(Sample)
            .where(Sample.run_id == run_id, Sample.sample_code == code)
        ).one()
        unit_id = db.scalar(select(Unit.id).where(Unit.symbol == unit))
        result.canonical_unit_id = unit_id
        # An assay is eligible only while its recorded evidence names its canonical unit.
        assert result.result_metadata is not None
        metadata = dict(result.result_metadata)
        metadata[EVIDENCE_KEY] = {**metadata[EVIDENCE_KEY], "canonical_unit_id": str(unit_id)}
        result.result_metadata = metadata
        result.method = method
        db.commit()


def _glucose_channel(client, auth, run_id):
    job = ingest(client, auth, "channel.csv", "Time (h),Glucose (g/L)\n0,10\n1,11\n", run_id)
    assert job["status"] == "completed", job


def _compatibility(warnings):
    return [
        (item["code"], item["detail"]) for item in warnings if item["code"] in COMPATIBILITY_CODES
    ]


def _assert_incompatible(client, auth, run_ids, expected, **options):
    strict = _compare(client, auth, run_ids, compatibility_mode="strict", **options)
    assert strict.status_code == 422, strict.text
    refusal = strict.json()["detail"]
    assert refusal["code"] == "comparison_incompatible"
    assert _compatibility(refusal["warnings"]) == expected
    warned = _compare(client, auth, run_ids, **options)
    assert warned.status_code == 200, warned.text
    assert _compatibility(warned.json()["warnings"]) == expected
    return warned.json()


@pytest.mark.parametrize("group_by", ["run", "treatment"])
@pytest.mark.parametrize(
    ("first", "second", "requested_unit", "expected"),
    [
        ({}, {}, "kg", ("unsafe_conversion", {"requested_unit": "kg", "units": ["g/L"]})),
        ({}, {"unit": "mM"}, None, ("unit_mismatch", {"units": ["g/L", "mM"]})),
        (
            {"method": "HPLC"},
            {"method": "enzymatic"},
            None,
            ("method_mismatch", {"methods": ["HPLC", "enzymatic"]}),
        ),
    ],
    ids=["requested-unit", "unit", "method"],
)
def test_strict_compare_refuses_incompatible_assays(
    client, assay_auth, group_by, first, second, requested_unit, expected
):
    client.headers["Authorization"] = assay_auth
    run_ids = [create_run("First assay"), create_run("Second assay")]
    if group_by == "treatment":
        plan_treatment_cohort(client, run_ids, ["1", "1"])
    for run_id, fields in zip(run_ids, (first, second), strict=True):
        _assay(client, assay_auth, run_id, "S-1", **fields)

    code, detail = expected
    _assert_incompatible(
        client,
        assay_auth,
        run_ids,
        [(code, {"variable_name": "glucose", **detail})],
        group_by=group_by,
        requested_unit=requested_unit,
    )


@pytest.mark.parametrize("missing", ["relative_time", "absolute_timestamps", "anchor"])
@pytest.mark.parametrize("group_by", ["run", "treatment"])
def test_compatibility_leaves_out_assay_series_that_cannot_be_placed(
    client, assay_auth, subtests, group_by, missing
):
    client.headers["Authorization"] = assay_auth
    placed, excluded = create_run("Placed assay"), create_run("Excluded assay")
    if group_by == "treatment":
        plan_treatment_cohort(client, [placed, excluded], ["1", "1"])
    _assay(client, assay_auth, placed, "S-1", method="HPLC")
    _assay(client, assay_auth, excluded, "S-1", unit="mM", method="enzymatic")
    instant = datetime(2026, 4, 2, 13, tzinfo=UTC)
    with SessionLocal() as db:
        samples = {
            str(sample.run_id): sample
            for sample in db.scalars(select(Sample).where(Sample.run_id.in_([placed, excluded])))
        }
        if missing == "relative_time":
            samples[excluded].sample_time_hours = None
            samples[excluded].sample_ts_utc = instant
        else:
            samples[placed].sample_ts_utc = instant
            for run_id in [placed] if missing == "anchor" else [placed, excluded]:
                db.add(
                    RunEvent(
                        run_id=run_id,
                        event_type="Induction",
                        event_kind="induction",
                        event_ts_utc=instant,
                    )
                )
        db.commit()

    options = {
        "group_by": group_by,
        "event_anchor_kind": None if missing == "relative_time" else "induction",
        "requested_unit": "mM",
    }
    unsafe = {"variable_name": "glucose", "requested_unit": "mM", "units": ["g/L"]}
    modes = [{}] if group_by == "run" else [{"include_members": True}, {"include_members": False}]
    for mode in modes:
        with subtests.test(**mode):
            response = _compare(client, assay_auth, [placed, excluded], **options, **mode)
            assert response.status_code == 200, response.text
            body = response.json()
            assert [(item["run_id"], item["reason"]) for item in body["missing_series"]] == [
                (excluded, f"missing_{missing}")
            ]
            assert _compatibility(body["warnings"]) == [("unsafe_conversion", unsafe)]

    if group_by == "run":
        alone = _compare(client, assay_auth, [excluded], **{**options, "requested_unit": "kg"})
        assert alone.status_code == 200, alone.text
        assert _compatibility(alone.json()["warnings"]) == []


def test_strict_compare_checks_channel_and_assay_units_together(client, assay_auth, subtests):
    run = create_run("Channel and assay in different units")
    _glucose_channel(client, assay_auth, run)
    _assay(client, assay_auth, run, "S-1", unit="mM")

    units = {"variable_name": "glucose", "units": ["g/L", "mM"]}
    mismatch = ("unit_mismatch", units)
    unsafe = ("unsafe_conversion", {**units, "requested_unit": "kg"})
    for unit, expected in {None: [mismatch], "kg": [mismatch, unsafe], "mM": [mismatch]}.items():
        with subtests.test(requested_unit=unit):
            payload = _assert_incompatible(client, assay_auth, [run], expected, requested_unit=unit)
            assert payload["metrics"][0]["units"] == ["g/L", "mM"]


@pytest.mark.parametrize("group_by", ["run", "treatment"])
def test_strict_compare_accepts_compatible_channels_and_assays(client, assay_auth, group_by):
    client.headers["Authorization"] = assay_auth
    run_ids = [create_run("First run"), create_run("Second run")]
    if group_by == "treatment":
        plan_treatment_cohort(client, run_ids, ["1", "1"])
    for run_id in run_ids:
        _glucose_channel(client, assay_auth, run_id)
        _assay(client, assay_auth, run_id, "S-1", method="HPLC")
    # A quality-excluded assay is not compared, so its unit and method cannot conflict.
    _assay(client, assay_auth, run_ids[0], "S-2", unit="mM", method="enzymatic", quality="bad")

    options = {"group_by": group_by, "requested_unit": "g/L", "include_members": True}
    if group_by == "run":
        del options["include_members"]
    strict = _compare(client, assay_auth, run_ids, compatibility_mode="strict", **options)
    assert strict.status_code == 200, strict.text
    payload = strict.json()
    assert _compatibility(payload["warnings"]) == []
    assert [item["values"] for item in payload["series"]] == [[10.0, 11.0]] * 2
    assert [item["values"] for item in payload["assay_series"]] == [[2.0]] * 2
    assert [(item["quality"], item["count"]) for item in payload["quality_exclusions"]] == [
        ("bad", 1)
    ]
    if group_by == "treatment":
        compared = [line for line in payload["treatment_series"] if line["run_ids"]]
        assert [(line["run_ids"], line["excluded_runs"]) for line in compared] == [
            (run_ids, [])
        ] * 2


@pytest.fixture
def hidden_assay_run(client, assay_auth):
    run = create_run("Assays in another workspace")
    _upload_assays(client, assay_auth, run, "Hidden,,4,glucose,2,g/L,good\n")
    return run


def test_compare_with_a_run_of_another_workspace_is_not_found(
    client, hidden_assay_run, compare_env
):
    with SessionLocal() as db:
        seed_development(db)
    hidden = compare_cohort(client, [hidden_assay_run], metrics=["glucose"], event_anchor_kind=None)
    unknown = compare_cohort(client, [str(uuid4())], metrics=["glucose"], event_anchor_kind=None)
    assert hidden.status_code == unknown.status_code == 404
    assert hidden.json()["detail"] == {"code": "comparison_runs_not_found"}
    assert hidden.content == unknown.content


def test_a_bad_reading_cannot_restore_the_previous_number_after_a_missing_sample(
    client, assay_auth
):
    run = create_run("off scale")
    _upload_assays(
        client,
        assay_auth,
        run,
        "A,,24,glucose,5,g/L,good\nB,,48,glucose,n.d.,g/L,good\nC,,72,glucose,9,g/L,bad\n",
    )
    response = _compare(client, assay_auth, [run], quality=["good", "bad"])
    assert response.status_code == 200, response.text
    (series,) = response.json()["assay_series"]
    assert series["summary"]["last"] is None


@pytest.mark.reference
def test_absolute_last_uses_instants_even_when_only_one_sample_has_hours(client, assay_auth):
    run = create_run("Mixed sample clocks")
    job = ingest(
        client,
        assay_auth,
        "mixed.csv",
        "sample_code,sample_timestamp,sample_time_hours,analyte,value,unit\n"
        "A,2026-04-02T13:00:00Z,,glucose,5,g/L\n"
        "B,2026-04-02T14:00:00Z,2,glucose,n.d.,g/L\n",
        run,
        file_kind="assay",
    )
    assert job["status"] == "completed", job
    response = _compare(client, assay_auth, [run], alignment="absolute")
    assert response.status_code == 200, response.text
    (series,) = response.json()["assay_series"]
    assert series["summary"]["last"] is None
