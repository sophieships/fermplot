import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import MeasurementChannel, Unit
from tests.proving_ground.generate import Point, Truth
from tests.proving_ground.stored import stored
from tests.unit_resolution_support import (
    INGEST_WORKSPACE_SLUG,
    create_run,
    ingest,
    prepare_ingest_env,
)

pytestmark = pytest.mark.integration


def test_converted_readings_must_keep_unit_value_elapsed_time_and_run(
    requires_postgres, client, tmp_path, monkeypatch
):
    auth = prepare_ingest_env(monkeypatch, tmp_path / "uploads")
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
    with SessionLocal() as db:

        def check():
            return stored(db, INGEST_WORKSPACE_SLUG, tmp_path, truth)["data.csv"]

        channel = db.scalars(select(MeasurementChannel)).one()
        initial = check()
        assert initial.status == "read", initial.model_dump_json()
        assert check().harvest[0].value == 1.5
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
        channel.unit_evidence = None
        db.flush()
        assert check().status == "withheld"

    extra = "Time (h),Glucose (g/L)\n0,2\n"
    (files / "later.csv").write_text(extra)
    ingest(client, auth, "later.csv", extra, create_run("Another flask"))
    truth.readings["later.csv"] = [
        Point(row=2, column=2, vessel="V01", metric="Glucose", unit="g/L", value=2, time=0)
    ]
    with SessionLocal() as db:
        checks = stored(db, INGEST_WORKSPACE_SLUG, tmp_path, truth)
        assert checks["later.csv"].status == "silently wrong import"
        assert checks["later.csv"].problems
