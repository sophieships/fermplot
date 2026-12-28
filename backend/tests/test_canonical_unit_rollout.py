"""Atomic operator catalog adoption and historical assay preservation."""

import json
import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.db.adopt_canonical_units import CanonicalUnitPlan, adopt_canonical_units
from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import COMPANY_HISTORY_ID, DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    AssayResult,
    AuditLog,
    DataSource,
    MeasurementChannel,
    MeasurementType,
    MetricRevision,
    Run,
    Sample,
    TargetType,
    Unit,
    UploadedFile,
)
from app.services.audit import stage_required_audit
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.scientific_eligibility import assay_ineligibility_reason
from tests.scientific_read_fixtures import FixtureReading, establish_scientific_read_fixture


@pytest.mark.parametrize(
    ("module", "option"),
    [("pilot_catalogue", "--register"), ("adopt_canonical_units", "--apply")],
)
def test_catalogue_operator_help_requires_no_application_database(module, option):
    env = os.environ.copy()
    env.pop("DATABASE_URL", None)
    env.pop("MIGRATION_DATABASE_URL", None)
    help_result = subprocess.run(
        [sys.executable, "-m", f"app.db.{module}", "--help"],
        cwd=Path(__file__).resolve().parents[1],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert help_result.returncode == 0, help_result.stderr
    assert option in help_result.stdout


@pytest.fixture
def rollout_database(guarded_database, monkeypatch):
    monkeypatch.setenv("ENV", "development")
    engine = create_engine(guarded_database.database_url)
    with Session(engine) as db:
        seed_development(db)
        canonical = Unit(
            id=uuid4(), symbol="rollout_g/L", name="Rollout g/L", unit_type="concentration"
        )
        reported = Unit(
            id=uuid4(),
            symbol="rollout_mg/L",
            name="Rollout mg/L",
            unit_type="concentration",
            base_unit_id=canonical.id,
            conversion_factor_numerator=1,
            conversion_factor_denominator=1000,
        )
        metric = MeasurementType(
            id=uuid4(), code="rollout_metric", name="Rollout", current_version=1
        )
        db.add_all([canonical, reported, metric])
        db.flush()
        ids = []
        for workspace in [DEVELOPMENT_SANDBOX_ID, COMPANY_HISTORY_ID]:
            run = Run(id=uuid4(), workspace_id=workspace, name="Rollout run", status="completed")
            db.add(run)
            db.flush()
            sample = Sample(id=uuid4(), run_id=run.id, sample_code="S1", sample_time_hours=1)
            db.add(sample)
            db.flush()
            result = AssayResult(
                id=uuid4(),
                run_id=run.id,
                sample_id=sample.id,
                measurement_type_id=metric.id,
                measurement_type_version=1,
                unit_id=reported.id,
                value_numeric=1000,
                quality="good",
            )
            db.add(result)
            establish_scientific_read_fixture(
                db,
                readings=[
                    FixtureReading(
                        workspace_id=workspace,
                        run_id=run.id,
                        measurement_type_id=metric.id,
                        measurement_type_version=1,
                        unit_id=reported.id,
                        value_numeric=1000,
                        time_hours=1,
                        quality="good",
                    )
                ],
            )
            ids.append((run.id, result.id, sample.id, workspace))
        db.commit()
        plan = CanonicalUnitPlan(workspace_scope="all", units={metric.code: canonical.symbol})
        yield db, plan, metric.id, reported.id, canonical.id, ids
    engine.dispose()


@pytest.mark.integration
def test_catalog_and_historical_assays_commit_once_in_their_own_workspaces(rollout_database):
    db, plan, metric_id, reported_id, canonical_id, ids = rollout_database
    foam = MeasurementType(id=uuid4(), code="rollout_foam", name="Foam Proxy", current_version=1)
    db.add(foam)
    db.flush()
    retained = AssayResult(
        id=uuid4(),
        run_id=ids[0][0],
        sample_id=ids[0][2],
        measurement_type_id=foam.id,
        measurement_type_version=1,
        value_numeric=0.3,
        quality="good",
    )
    db.add(retained)
    db.commit()
    plan = CanonicalUnitPlan(workspace_scope="all", units={**plan.units, foam.code: None})
    dry = adopt_canonical_units(db, plan, actor="rollout test")
    db.commit()
    assert dry["assays_changed"] == 2
    assert db.get_one(MeasurementType, metric_id).default_unit_id is None
    report = adopt_canonical_units(db, plan, actor="rollout test", apply=True)
    db.commit()
    assert report["changed_runs"] == 2
    db.refresh(retained)
    assert report["retained_without_canonical_unit"] == 1
    assert (retained.value_numeric, retained.unit_id, retained.canonical_value_numeric) == (
        0.3,
        None,
        None,
    )

    metric = db.get_one(MeasurementType, metric_id)
    db.refresh(metric)
    assert (metric.default_unit_id, metric.current_version) == (canonical_id, 2)
    assert db.scalar(select(func.count()).select_from(MetricRevision)) == 1
    for run_id, result_id, sample_id, workspace_id in ids:
        result = db.get_one(AssayResult, result_id)
        assert (result.sample_id, result.unit_id, result.value_numeric) == (
            sample_id,
            reported_id,
            1000,
        )
        assert (result.canonical_unit_id, result.canonical_value_numeric) == (canonical_id, 1)
        assert db.get_one(Run, run_id).data_revision == 1
        event = db.scalar(select(AuditLog).where(AuditLog.target_id == str(run_id)))
        assert event.workspace_id == workspace_id
        assert event.after_json["operation"] == "canonical_assay_backfill"
        channel = db.scalar(select(MeasurementChannel).where(MeasurementChannel.run_id == run_id))
        assert channel is not None
        assert (channel.value[0], channel.unit_id) == (1000, reported_id)
    replay = adopt_canonical_units(db, plan, actor="rollout test", apply=True)
    db.commit()
    assert replay["changed_runs"] == 0
    assert replay["catalog_changes"] == []
    assert db.scalar(select(func.count()).select_from(AuditLog)) == 3


@pytest.mark.integration
def test_adoption_refuses_to_hide_a_historical_numeric_result(rollout_database):
    db, plan, metric_id, _reported, _canonical, ids = rollout_database
    result = db.get_one(AssayResult, ids[0][1])
    result.unit_id = None
    db.commit()
    with pytest.raises(ValueError, match="without a convertible reported unit"):
        adopt_canonical_units(db, plan, actor="rollout test", apply=True)
    db.rollback()
    assert db.get_one(MeasurementType, metric_id).default_unit_id is None
    assert all(db.get_one(AssayResult, row[1]).canonical_value_numeric is None for row in ids)
    assert db.scalar(select(func.count()).select_from(AuditLog)) == 0


@pytest.mark.integration
def test_backfill_refuses_a_stored_gas_reference_with_the_wrong_factor(rollout_database):
    db, _plan, metric_id, _reported, _canonical, ids = rollout_database
    metric = db.get_one(MeasurementType, metric_id)
    metric.quantity_kind = "inlet_gas_flow"
    reference = db.scalars(select(Unit).filter_by(symbol="SL/min 20°C 1 atm")).one()
    reference.conversion_factor_numerator = 5
    reference.conversion_factor_denominator = 2
    for _, result_id, _, _ in ids:
        result = db.get_one(AssayResult, result_id)
        result.unit_id = reference.id
        result.value_numeric = 2
    db.commit()
    plan = CanonicalUnitPlan(workspace_scope="all", units={"rollout_metric": "mol/h"})

    with pytest.raises(
        ValueError, match="rejects 'SL/min 20°C 1 atm' for analyte 'rollout_metric'"
    ):
        adopt_canonical_units(db, plan, actor="rollout test", apply=True)
    db.rollback()

    assert db.get_one(MeasurementType, metric_id).default_unit_id is None
    for run_id, result_id, _, _ in ids:
        result = db.get_one(AssayResult, result_id)
        assert (result.value_numeric, result.canonical_unit_id, result.canonical_value_numeric) == (
            2,
            None,
            None,
        )
        assert db.get_one(Run, run_id).data_revision == 0
    assert db.scalar(select(func.count()).select_from(AuditLog)) == 0


@pytest.mark.integration
def test_backfill_failure_rolls_back_assays_catalog_revisions_and_audit(
    rollout_database, monkeypatch
):
    db, plan, metric_id, _reported, _canonical, ids = rollout_database

    def fail_metric_audit(*args, **kwargs):
        if kwargs["target_type"] == TargetType.METRIC:
            raise RuntimeError("injected failure after catalog and run revisions")
        return stage_required_audit(*args, **kwargs)

    monkeypatch.setattr("app.db.adopt_canonical_units.stage_required_audit", fail_metric_audit)
    with pytest.raises(RuntimeError, match="injected failure"):
        adopt_canonical_units(db, plan, actor="rollout test", apply=True)
    db.rollback()
    assert db.get_one(MeasurementType, metric_id).default_unit_id is None
    assert all(db.get_one(AssayResult, row[1]).canonical_value_numeric is None for row in ids)
    assert all(db.get_one(Run, row[0]).data_revision == 0 for row in ids)
    assert db.get_one(MeasurementType, metric_id).current_version == 1
    assert db.scalar(select(func.count()).select_from(MetricRevision)) == 0
    assert db.scalar(select(func.count()).select_from(AuditLog)) == 0


def _apply_plan(plan_path, environment, *flags):
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "app.db.adopt_canonical_units",
            "--plan",
            str(plan_path),
            "--actor",
            "rollout test",
            "--apply",
            *flags,
        ],
        cwd=Path(__file__).resolve().parents[1],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.integration
def test_filled_airflow_plan_skips_while_an_assay_write_is_open(
    rollout_database, guarded_database, tmp_path
):
    db, _plan, _metric_id, _reported, _canonical, ids = rollout_database
    plan = CanonicalUnitPlan(workspace_scope="all", units={"airflow_lpm": "mol/h"})
    adopt_canonical_units(db, plan, actor="rollout test", apply=True)
    db.commit()
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(plan.model_dump_json())

    with db.begin():
        assay = db.get_one(AssayResult, ids[0][1])
        assay.value_numeric = 2000
        db.flush()
        adopted = _apply_plan(plan_path, guarded_database.child_environment(), "--fill")

        assert adopted.returncode == 0, adopted.stderr
        assert json.loads(adopted.stdout) == {"apply": True, "skipped": True}


@pytest.mark.integration
@pytest.mark.parametrize("strict", ["true", "false"], ids=["strict", "non-strict"])
def test_adoption_whose_audit_fails_exits_non_zero_and_commits_nothing(
    rollout_database, rejecting_audit, guarded_database, tmp_path, strict
):
    db, plan, metric_id, _reported, _canonical, ids = rollout_database
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(plan.model_dump_json())

    adopted = _apply_plan(
        plan_path, {**guarded_database.child_environment(), "AUDIT_STRICT": strict}
    )

    assert adopted.returncode != 0
    assert "forced audit failure" in adopted.stderr
    with Session(db.get_bind()) as committed:
        assert committed.get_one(MeasurementType, metric_id).default_unit_id is None
        assert all(
            committed.get_one(AssayResult, row[1]).canonical_value_numeric is None for row in ids
        )
        assert all(committed.get_one(Run, row[0]).data_revision == 0 for row in ids)
        assert committed.scalar(select(func.count()).select_from(MetricRevision)) == 0
        assert committed.scalar(select(func.count()).select_from(AuditLog)) == 0


def _millimolar_assay(db, ids, metric_code):
    units = {unit.symbol: unit for unit in db.scalars(select(Unit))}
    metric = db.scalars(select(MeasurementType).filter_by(code=metric_code)).one()
    metric.default_unit_id = units["g/L"].id
    run_id, _result_id, sample_id, _workspace_id = ids[0]
    result = AssayResult(
        id=uuid4(),
        run_id=run_id,
        sample_id=sample_id,
        measurement_type_id=metric.id,
        measurement_type_version=metric.current_version,
        unit_id=units["mM"].id,
        value_numeric=10,
        quality="good",
    )
    db.add(result)
    db.commit()
    plan = CanonicalUnitPlan(
        workspace_scope="all", units={metric_code: "mg/L"}, replaces={metric_code: "g/L"}
    )
    return plan, metric, result, units


@pytest.mark.integration
def test_an_assay_held_through_its_species_converts_to_the_new_canonical_unit(rollout_database):
    db, _plan, _metric_id, _reported, _canonical, ids = rollout_database
    plan, _metric, result, units = _millimolar_assay(db, ids, "acetate_conc")

    report = adopt_canonical_units(db, plan, actor="rollout test", apply=True)
    db.commit()

    assert report["catalog_changes"] == [
        {"code": "acetate_conc", "unit": "mg/L", "replaced": "g/L"}
    ]
    db.refresh(result)
    assert (result.value_numeric, result.unit_id, result.canonical_unit_id) == (
        10,
        units["mM"].id,
        units["mg/L"].id,
    )
    assert result.canonical_value_numeric == pytest.approx(590.44, rel=1e-12)
    evidence = result.result_metadata["scientific_unit_evidence"]
    assert (evidence["species"], evidence["unit_resolution"]) == ("acetate", "resolved")
    assert evidence["molar_mass"] == pytest.approx(59.044, rel=1e-12)
    reason = assay_ineligibility_reason(
        AssayResult, unit_fingerprints=unit_evidence_fingerprints(db)
    )
    assert db.scalar(select(reason).where(AssayResult.id == result.id)) is None

    audits = db.scalar(select(func.count()).select_from(AuditLog))
    replay = adopt_canonical_units(db, plan, actor="rollout test", apply=True)
    db.commit()
    assert (replay["changed_runs"], replay["catalog_changes"]) == (0, [])
    assert db.scalar(select(func.count()).select_from(AuditLog)) == audits
    db.refresh(result)
    assert result.result_metadata["scientific_unit_evidence"] == evidence
    assert result.canonical_value_numeric == pytest.approx(590.44, rel=1e-12)


@pytest.mark.integration
def test_an_assay_whose_metric_has_no_species_refuses_the_plan(rollout_database):
    db, _plan, _metric_id, _reported, _canonical, ids = rollout_database
    db.add(MeasurementType(id=uuid4(), code="rollout_solute", name="Solute", current_version=1))
    db.flush()
    plan, metric, result, units = _millimolar_assay(db, ids, "rollout_solute")

    with pytest.raises(ValueError, match="metric_species_missing"):
        adopt_canonical_units(db, plan, actor="rollout test", apply=True)
    db.rollback()

    assert db.get_one(MeasurementType, metric.id).default_unit_id == units["g/L"].id
    stored = db.get_one(AssayResult, result.id)
    assert (stored.canonical_unit_id, stored.result_metadata) == (None, None)
    assert all(db.get_one(Run, row[0]).data_revision == 0 for row in ids)
    assert db.scalar(select(func.count()).select_from(MetricRevision)) == 0
    assert db.scalar(select(func.count()).select_from(AuditLog)) == 0


@pytest.mark.integration
def test_legacy_corpus_unit_is_recovered_from_its_explicit_original_header(rollout_database):
    db, plan, _metric_id, reported_id, canonical_id, ids = rollout_database
    run_id, result_id, _sample_id, workspace_id = ids[0]
    uploaded = UploadedFile(
        id=uuid4(),
        workspace_id=workspace_id,
        filename="historical.csv",
        file_size=100,
        status="completed",
    )
    db.add(uploaded)
    db.flush()
    source = DataSource(
        id=uuid4(),
        workspace_id=workspace_id,
        run_id=run_id,
        uploaded_file_id=uploaded.id,
        source_kind="timeseries",
        source_type="csv_upload",
        source_name="historical.csv",
    )
    db.add(source)
    db.flush()
    result = db.get_one(AssayResult, result_id)
    result.unit_id = None
    result.data_source_id = source.id
    result.method = "synthetic_csv"
    result.result_metadata = {"synthetic": True, "column_name": "Metric (rollout_mg/L)"}
    db.commit()
    report = adopt_canonical_units(db, plan, actor="rollout test", apply=True)
    db.commit()
    db.refresh(result)
    assert report["reported_units_recovered"] == 1
    assert (result.unit_id, result.canonical_unit_id, result.canonical_value_numeric) == (
        reported_id,
        canonical_id,
        1,
    )
    assert result.value_numeric == 1000
    event = db.scalar(select(AuditLog).where(AuditLog.target_id == str(run_id)))
    assert event.after_json["reported_units_recovered_from_headers"] == {"rollout_mg/L": 1}
