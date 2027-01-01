from hashlib import sha256
from secrets import token_urlsafe

import pytest
from sqlalchemy import delete, select

from app.db.database import SessionLocal
from app.db.seeds.metrics import get_metrics
from app.models.domain import DataSource, IngestionJob, MeasurementChannel, MeasurementType, Unit
from app.services.pilot_plan_selection import active_plan
from tests.browser_journey import seed_workspaces
from tests.proving_ground.generate import Answer, Point, Truth
from tests.proving_ground.stored import Installation, stored
from tests.unit_resolution_support import (
    INGEST_WORKSPACE_SLUG,
    adopt_default_units,
    create_run,
    ingest,
    prepare_ingest_env,
    seed_failed_source,
)

pytestmark = pytest.mark.integration


def test_browser_workspaces_start_with_release_approvals(requires_postgres):
    with SessionLocal() as db:
        db.execute(
            delete(MeasurementType).where(
                MeasurementType.code.in_([metric["code"] for metric in get_metrics()])
            )
        )
        db.commit()
    seed_workspaces(token_urlsafe(32), ["first", "second"])
    with SessionLocal() as db:
        assert active_plan(db) is not None


@pytest.fixture
def flask(requires_postgres, client, tmp_path, monkeypatch, request):
    auth = prepare_ingest_env(monkeypatch, tmp_path / "uploads")
    if getattr(request, "param", None):
        adopt_default_units({"glucose": request.param})
    run = create_run("Flask")
    files = tmp_path / "files"
    files.mkdir()
    (tmp_path / "lab.toml").write_text("""
story = "Shake flask"
job = "Final glucose"
seed = 1
model = "yeast_ethanol"
scale_l = 0.25
duration_h = 2
answers = [{metric="Glucose", unit="g/L", tolerance=0.001}]
left_out = []
[files."data.csv"]
kind = "controller"
columns = ["Glucose (g/L)"]
report_mg_l = ["Glucose (g/L)"]
[files."later.csv"]
kind = "controller"
columns = ["Glucose (g/L)"]
""")
    payload = "Time (h),Glucose (mg/L)\n0,2000\n1,1750\n2,1500\n"
    (files / "data.csv").write_text(payload)
    ingest(client, auth, "data.csv", payload, run)
    points = [
        Point(row=i + 2, column=2, vessel="V01", metric="Glucose", value=value, unit="mg/L", time=i)
        for i, value in enumerate([2000, 1750, 1500])
    ]
    truth = Truth(answers=[], left_out=[], readings={"data.csv": points})
    return auth, run, truth


def test_converted_readings_must_keep_unit_value_elapsed_time_and_run(flask, client, tmp_path):
    auth, _, truth = flask
    files = tmp_path / "files"
    with SessionLocal() as db:

        def check():
            return stored(db, INGEST_WORKSPACE_SLUG, tmp_path, truth)["data.csv"]

        channel = db.scalars(select(MeasurementChannel)).one()
        initial = check()
        assert initial.status == "read", initial.model_dump_json()
        assert check().selected[0].value == 1.5
        for field, broken in [
            ("value", [2.0, 1750.0, 1.5]),
            ("unit_id", db.scalar(select(Unit.id).where(Unit.symbol == "kg"))),
            ("time_hours", [0.0, 1.2, 2.0]),
        ]:
            with db.begin_nested() as change:
                setattr(channel, field, broken)
                db.flush()
                assert check().status == "silently wrong import", field
                change.rollback()
        with db.begin_nested() as change:
            channel.value_condition = [0, 1, 0]
            channel.value = [2.0, float("nan"), 1.5]
            db.flush()
            unavailable = check()
            assert unavailable.status == "withheld"
            assert unavailable.withheld["unavailable"] == 1
            expected = truth.readings["data.csv"]
            gap = expected.pop(1)
            assert check().status == "withheld"
            expected.insert(1, gap)
            change.rollback()
        channel.unit_evidence = None
        db.flush()
        assert check().status == "withheld"

    extra = "Time (h),Glucose (g/L)\n3,2\n"
    (files / "later.csv").write_text(extra)
    ingest(client, auth, "later.csv", extra, create_run("Another flask"))
    truth.readings["later.csv"] = [
        Point(row=2, column=2, vessel="V01", metric="Glucose", unit="g/L", value=2, time=3)
    ]
    with SessionLocal() as db:
        checks = stored(db, INGEST_WORKSPACE_SLUG, tmp_path, truth)
        assert checks["later.csv"].status == "silently wrong import"
        assert checks["later.csv"].problems == ["Wrong run for V01 in Another flask"]


def test_missing_unit_means_ph_only_for_a_metric_configured_in_ph(flask, client, tmp_path):
    auth, run, truth = flask
    adopt_default_units({"ph": "pH"})
    data = "Time (h),pH (pH)\n0,6.8\n"
    (tmp_path / "files" / "later.csv").write_text(data)
    ingest(client, auth, "later.csv", data, run)
    ph = Point(row=2, column=2, vessel="V01", metric="pH", unit=None, value=6.8, time=0)
    truth.readings["later.csv"] = [ph]
    with SessionLocal() as db:
        checks = stored(db, INGEST_WORKSPACE_SLUG, tmp_path, truth)
        assert all(c.status == "read" for c in checks.values()), checks
        truth.readings["later.csv"] = [ph.model_copy(update={"unit": "kg"})]
        checks = stored(db, INGEST_WORKSPACE_SLUG, tmp_path, truth)
        assert checks["later.csv"].status == "silently wrong import"


def test_missing_reading_cannot_be_hidden_by_other_correct_readings(flask, tmp_path):
    _, _, truth = flask
    points = truth.readings["data.csv"]
    points.append(points[-1].model_copy(update={"time": 3, "row": 5}))
    with SessionLocal() as db:
        check = stored(db, INGEST_WORKSPACE_SLUG, tmp_path, truth)["data.csv"]
        assert check.status == "silently wrong import"
        assert check.missing == 1 and check.unexpected == 0


def test_a_context_file_cannot_contribute_readings(flask, client, tmp_path):
    auth, run, truth = flask
    ingest(client, auth, "extra.csv", "Time (h),Glucose (g/L)\n3,7\n", run)
    with SessionLocal() as db:
        checks = stored(db, INGEST_WORKSPACE_SLUG, tmp_path, truth)
        assert checks["data.csv"].status == "read"
        assert checks["Workspace"].status == "silently wrong import"
        assert any("extra.csv" in issue for issue in checks["Workspace"].problems)
        assert any("channel" in issue for issue in checks["Workspace"].problems)


def test_a_correction_cannot_leave_two_active_values(flask, client, tmp_path):
    auth, run, truth = flask
    payload = "Time (h),Glucose (g/L)\n1,1.8\n"
    (tmp_path / "files" / "later.csv").write_text(payload)
    ingest(client, auth, "later.csv", payload, run)
    second = Point(row=2, column=2, vessel="V01", metric="Glucose", unit="g/L", value=1.8, time=1)
    truth.readings["later.csv"] = [second]
    with SessionLocal() as db:
        checks = stored(db, INGEST_WORKSPACE_SLUG, tmp_path, truth)
        assert checks["later.csv"].status == "silently wrong import"
        assert "2 values" in checks["later.csv"].problems[0]
        truth.readings["later.csv"] = [second.model_copy(update={"replicate": True})]
        assert all(
            c.status == "read" for c in stored(db, INGEST_WORKSPACE_SLUG, tmp_path, truth).values()
        )


def test_failed_attempt_without_points_is_friction_after_a_retry(flask, tmp_path):
    _, _, truth = flask
    _, source_id, _ = seed_failed_source("parse_error")
    with SessionLocal() as db:
        source = db.get(DataSource, source_id)
        assert source
        source.checksum = sha256((tmp_path / "files" / "data.csv").read_bytes()).hexdigest()
        db.flush()
        check = stored(db, INGEST_WORKSPACE_SLUG, tmp_path, truth)["data.csv"]
        assert check.status == "read"
        assert len(check.friction) == 1


@pytest.mark.parametrize("flask", ["mg/L"], indirect=True)
def test_an_installation_with_milligrams_scores_in_its_own_unit(flask, tmp_path):
    from tests.proving_ground.manifest import load

    _, _, truth = flask
    with SessionLocal() as db:
        units = Installation(db, load(tmp_path).catalog())
        answer = units.convert(
            Answer(vessel="V01", metric="Glucose", unit="g/L", value=1.5, tolerance=0.001)
        )
        assert (answer.value, answer.unit, answer.tolerance) == (1500, "mg/L", 1)
        check = stored(db, INGEST_WORKSPACE_SLUG, tmp_path, truth, units)["data.csv"]
        assert check.status == "read"
        assert check.selected[0].value == 1500
        assert check.selected[0].unit == "mg/L"


def test_a_workbook_claims_rows_by_sheet_vessel_and_start(
    requires_postgres, client, tmp_path, monkeypatch
):
    from tests.layout_profile_fixtures import timestamp, value
    from tests.unit_resolution_support import keyed, run_ingestion_worker
    from tests.workbook_fixtures import Sheet, sheet_profile, workbook

    auth = prepare_ingest_env(monkeypatch, tmp_path / "uploads")
    (tmp_path / "lab.toml").write_text("""
story="Two reference solutions"
job="Check each reading"
duration_h=1
vessel_labels=["Copper","Tin"]
start=2024-10-18T09:00:00Z
[files."samples.xlsx"]
kind="meter"
""")
    files = tmp_path / "files"
    files.mkdir()
    headers = ["Time", "Glucose (g/L)"]
    clock = "2024-10-18T09:00:00+00:00"
    sheets = {"Left": ("Copper", 2.5), "Right": ("Tin", 4.75)}
    data = workbook({name: Sheet([headers, [clock, level]]) for name, (_, level) in sheets.items()})
    (files / "samples.xlsx").write_bytes(data)
    points = []
    for name, (vessel, level) in sheets.items():
        profile = sheet_profile(headers, [timestamp(), value()], sheet=name)
        response = client.post(
            "/api/upload",
            files={
                "file": (
                    "samples.xlsx",
                    data,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
            data={
                "timezone": "UTC",
                "run_id": create_run(vessel),
                "layout_profile": profile.model_dump_json(),
            },
            headers=keyed({"Authorization": auth}),
        )
        assert response.status_code == 202, response.text
        run_ingestion_worker()
        points.append(
            Point(
                vessel=vessel,
                sheet=name,
                row=2,
                column=2,
                time=clock,
                metric="Glucose",
                unit="g/L",
                value=level,
            )
        )
    truth = Truth(answers=[], readings={"samples.xlsx": points}, left_out=[])
    with SessionLocal() as db:
        check = stored(db, INGEST_WORKSPACE_SLUG, tmp_path, truth)["samples.xlsx"]
        assert check.status == "read", check.model_dump_json()
        assert len(set(check.runs.values())) == 2
        truth.readings["samples.xlsx"][0] = points[0].model_copy(update={"sheet": "Right"})
        assert (
            stored(db, INGEST_WORKSPACE_SLUG, tmp_path, truth)["samples.xlsx"].status
            == "silently wrong import"
        )


def test_unimported_extension_keeps_the_original_readings_active(flask, tmp_path):
    from tests.proving_ground.packages_io import read_key

    _, _, truth = flask
    points = truth.readings["data.csv"]
    truth.answers = [Answer(vessel="V01", metric="Glucose", unit="g/L", value=1.5, tolerance=0.001)]
    first, second = tmp_path / "1", tmp_path / "2"
    first.mkdir()
    (tmp_path / "files").rename(first / "files")
    (first / "truth.json").write_text(truth.model_dump_json())
    (second / "files").mkdir(parents=True)
    data = (first / "files/data.csv").read_text()
    (second / "files/data.csv").write_text(data + "3,1200\n")
    points.append(points[-1].model_copy(update={"row": 5, "time": 3.0, "value": 1200.0}))
    (second / "truth.json").write_text(truth.model_dump_json())
    with SessionLocal() as db:
        checks = stored(db, INGEST_WORKSPACE_SLUG, second, read_key(second))
        assert checks["1/data.csv"].status == "read"
        assert checks["2/data.csv"].status == "not imported"


def test_sample_label_belongs_to_the_stored_row(flask, tmp_path):
    _, _, truth = flask
    points = truth.readings["data.csv"]
    points[0] = points[0].model_copy(update={"sample": "S1"})
    points[1] = points[1].model_copy(update={"sample": "S2"})
    with SessionLocal() as db:
        job = db.scalars(select(IngestionJob)).one()
        for labels, outcome in [
            ({"0": "S1", "1": "S2"}, "read"),
            ({"0": "S2", "1": "S1"}, "silently wrong import"),
            ({"0": "S1"}, "lost sample IDs"),
        ]:
            job.step_details = {**(job.step_details or {}), "parse": {"sample_codes": labels}}
            db.flush()
            check = stored(db, INGEST_WORKSPACE_SLUG, tmp_path, truth)["data.csv"]
            assert check.status == outcome
