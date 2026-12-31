"""Metric-local catalogue changes through ingestion, chart reads and stale detection."""

from fractions import Fraction

import pytest
from sqlalchemy import event, select

from app.db.database import SessionLocal, scientific_read_session
from app.models.domain import MeasurementType, Unit
from app.services.scientific_catalog import (
    stale_observation_count,
    unit_evidence_fingerprints,
    workspace_has_stale_catalogue,
)
from tests.unit_resolution_support import (
    INGEST_WORKSPACE_ID,
    create_run,
    ingest,
    prepare_ingest_env,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def authored_run(requires_postgres, monkeypatch, tmp_path, client):
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    with SessionLocal() as db:
        temperature = db.scalar(
            select(MeasurementType).where(MeasurementType.code == "temperature")
        )
        temperature.default_unit_id = db.execute(
            select(Unit.id).where(Unit.symbol == "C")
        ).scalar_one()
        db.commit()
    run_id = create_run("per-metric-evidence")
    result = ingest(
        client,
        auth,
        "metrics.csv",
        "Time (h),Glucose (mg/L),Temperature (°C)\n0,1000,20\n1,2000,25\n",
        run_id,
    )
    assert result["status"] == "completed"
    return run_id, {"Authorization": auth}


@pytest.mark.parametrize(
    "change", ["unrelated", "presentation", "factor", "default", "metric", "offset", "base"]
)
def test_catalogue_edits_only_exclude_affected_metric(authored_run, client, change):
    run_id, headers = authored_run
    remains_eligible = change in {"unrelated", "presentation"}
    with SessionLocal() as db:
        assert stale_observation_count(db) == 0
        glucose = db.scalar(select(MeasurementType).where(MeasurementType.code == "glucose"))
        source = db.scalar(select(Unit).where(Unit.symbol == "mg/L"))
        if change == "unrelated":
            db.add(MeasurementType(code="new_metric", name="New metric"))
            db.add(Unit(symbol="new_root", name="Unrelated root", unit_type="test"))
            db.scalar(select(Unit).where(Unit.symbol == "RPM")).set_conversion_factor(Fraction(2))
        elif change == "presentation":
            glucose.name = "Revised glucose"
            glucose.quality_rules = {"min": 0, "max": 10}
            source.name = "Revised unit name"
        elif change == "factor":
            source.set_conversion_factor(Fraction(1, 100))
        elif change == "default":
            glucose.default_unit_id = source.id
        elif change == "metric":
            glucose.basis = "dry_weight"
        elif change == "offset":
            source.set_conversion_offset(Fraction(1))
        else:
            source.base_unit_id = db.scalar(select(Unit.id).where(Unit.symbol == "RPM"))
        db.commit()
        assert workspace_has_stale_catalogue(db, INGEST_WORKSPACE_ID) is (not remains_eligible)
        assert stale_observation_count(db) == (0 if remains_eligible else 2)
    response = client.get(
        f"/api/runs/{run_id}/data?series_representation=acquisition-v2", headers=headers
    )
    assert response.status_code == 200, response.text
    data = response.json()
    values = {row["variable_name"]: row["values"] for row in data["variables"]}
    assert values == (
        {"glucose": [1, 2], "temperature": [20, 25]}
        if remains_eligible
        else {"temperature": [20, 25]}
    )
    assert [
        (row["variable_name"], row["ineligibility_reason"], row["count"])
        for row in data["eligibility_exclusions"]
    ] == ([] if remains_eligible else [("glucose", "unit_evidence_unreviewed", 2)])


def test_no_default_unit_ignores_unit_edits_but_rejects_cycles(requires_postgres):
    with SessionLocal() as db:
        metric = MeasurementType(code="unitless_fingerprint", name="Unitless")
        db.add(metric)
        db.flush()
        before = unit_evidence_fingerprints(db)[str(metric.id)]
        unit = db.scalar(select(Unit).order_by(Unit.id))
        unit.symbol = "unitless_test_unit"
        db.flush()
        assert unit_evidence_fingerprints(db)[str(metric.id)] == before
        metric.basis = "dry_weight"
        db.flush()
        assert unit_evidence_fingerprints(db)[str(metric.id)] != before
        unit.base_unit_id = unit.id
        db.flush()
        with pytest.raises(ValueError, match="cycle"):
            unit_evidence_fingerprints(db)


def test_a_read_snapshot_reads_unit_evidence_once_and_the_next_one_sees_catalogue_edits(
    authored_run,
):
    statements = []
    with SessionLocal() as writer:
        bind = writer.get_bind()
        glucose = writer.scalars(
            select(MeasurementType).where(MeasurementType.code == "glucose")
        ).one()
        with scientific_read_session(bind) as reader:
            event.listen(
                reader.connection(),
                "before_cursor_execute",
                lambda _conn, _cursor, statement, *_: statements.append(statement),
            )
            first = unit_evidence_fingerprints(reader)
            glucose.basis = "dry_weight"
            writer.flush()
            edited = unit_evidence_fingerprints(writer)
            assert edited[str(glucose.id)] != first[str(glucose.id)]
            writer.commit()
            assert not workspace_has_stale_catalogue(reader, INGEST_WORKSPACE_ID)
            statements.clear()
            assert unit_evidence_fingerprints(reader) == first
            assert statements == []

            reader.commit()
            assert unit_evidence_fingerprints(reader) == edited

        with scientific_read_session(bind) as reader:
            assert unit_evidence_fingerprints(reader) == edited
            assert workspace_has_stale_catalogue(reader, INGEST_WORKSPACE_ID)


def test_stale_total_is_a_separate_command_from_the_startup_seed(authored_run):
    from click.testing import CliRunner

    from app.db.seeds.runner import cli

    with SessionLocal() as db:
        db.scalar(select(Unit).where(Unit.symbol == "mg/L")).set_conversion_factor(Fraction(1, 100))
        db.commit()

    seeded = CliRunner().invoke(cli, ["metrics"])
    counted = CliRunner().invoke(cli, ["stale-count"])

    assert seeded.exit_code == 0, seeded.output
    assert "stale" not in seeded.output
    assert counted.exit_code == 0, counted.output
    assert counted.output.startswith("2 stale observations outside archived workspaces")
