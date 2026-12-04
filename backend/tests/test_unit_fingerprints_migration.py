"""Current evidence migrates to metric scope while stale evidence stays excluded."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, insert, inspect, select, text
from sqlalchemy.orm import Session, defer
from sqlalchemy.orm.attributes import set_committed_value

from app.core.digests import ASCII_COMPACT_STR, canonical_digest
from app.models.domain import (
    AssayResult,
    Measurement,
    MeasurementNormalized,
    MeasurementType,
    MetricMapping,
    Run,
    Sample,
    Unit,
    Workspace,
)
from app.services.acquisitions import create_manual_acquisition
from app.services.scientific_catalog import _conversion_trees
from app.services.scientific_eligibility import (
    EVIDENCE_KEY,
    REVIEW_KEY,
    assay_ineligibility_reason,
    record_assay_unit_evidence,
    record_normalization_unit_evidence,
)
from tests.channel_eligibility_fixtures import measurement_ineligibility_reason
from tests.migration_fixtures import _alembic, prepared_target
from tests.scientific_read_fixtures import establish_scientific_read_fixture

pytestmark = pytest.mark.integration
PREVIOUS = "set_based_inputs_20261014_01"
REVISION = "unit_fingerprints_20261014_01"
_REVISION_METRIC_FIELDS = (
    "id",
    "code",
    "default_unit_id",
    "data_type",
    "molar_mass",
    "method",
    "basis",
    "wavelength",
    "assay_type",
)


def _whole_catalogue_digest(db: Session) -> str:
    catalog = {
        table: [
            dict(row) for row in db.execute(text(f"SELECT * FROM {table} ORDER BY id")).mappings()
        ]
        for table in ("measurement_types", "units")
    }
    return canonical_digest(catalog, ASCII_COMPACT_STR)


def _fingerprints_at_revision(db: Session) -> dict[str, str]:
    trees = _conversion_trees(db)
    rows = db.execute(
        text(f"SELECT {', '.join(_REVISION_METRIC_FIELDS)} FROM measurement_types")
    ).mappings()
    return {
        str(row["id"]): canonical_digest(
            {
                "measurement_types": [dict(row)],
                "units": trees[row["default_unit_id"]]
                if row["default_unit_id"] is not None
                else [],
            },
            ASCII_COMPACT_STR,
        )
        for row in rows
    }


def _insert_as_stored(db: Session, result: AssayResult) -> None:
    stored = {column["name"] for column in inspect(db.connection()).get_columns("assay_results")}
    state = inspect(result)
    values = {
        attribute.columns[0].name: state.dict[attribute.key]
        for attribute in state.mapper.column_attrs
        if attribute.key in state.dict and attribute.columns[0].name in stored
    }
    db.execute(insert(AssayResult.__table__).values(values))


def test_current_evidence_and_reviews_migrate_and_downgrade(guarded_database):
    target = prepared_target(guarded_database, "unit_fingerprints", PREVIOUS)
    engine = create_engine(target.migration_database_url)
    try:
        with Session(engine) as db:
            workspace_id = db.scalar(select(Workspace.id).order_by(Workspace.id))
            unit = db.scalar(select(Unit).where(Unit.symbol == "g/L"))
            run_id = db.execute(
                text(
                    "INSERT INTO runs (workspace_id, name) "
                    "VALUES (:workspace_id, 'Fingerprint migration') RETURNING id"
                ),
                {"workspace_id": workspace_id},
            ).scalar_one()
            run = db.get_one(
                Run,
                run_id,
                options=[defer(Run.duration_hours), defer(Run.organism_code), defer(Run.strain)],
            )
            metric_id = uuid4()
            db.execute(
                insert(MeasurementType).values(
                    id=metric_id,
                    code="migration_metric",
                    name="Migration metric",
                    default_unit_id=unit.id,
                )
            )
            metric = db.scalars(
                select(MeasurementType)
                .where(MeasurementType.id == metric_id)
                .options(
                    defer(MeasurementType.quantity_kind),
                    defer(MeasurementType.species),
                    defer(MeasurementType.reported_as),
                )
            ).one()
            set_committed_value(metric, "quantity_kind", None)
            for ordinal in range(4):
                db.execute(
                    insert(Measurement).values(
                        id=uuid4(),
                        run_id=run.id,
                        workspace_id=workspace_id,
                        measurement_type_id=metric.id,
                        measurement_type_version=1,
                        unit_id=unit.id,
                        time_hours=ordinal,
                        value_numeric=ordinal + 1,
                        quality="good",
                    )
                )
            db.flush()
            global_digest = _whole_catalogue_digest(db)
            establish_scientific_read_fixture(
                db, run_ids=[run.id], catalogue={str(metric.id): global_digest}
            )
            observations = db.scalars(
                select(Measurement)
                .where(Measurement.run_id == run.id)
                .options(defer(Measurement.value_condition))
                .order_by(Measurement.time_hours)
            ).all()
            for ordinal, row in enumerate(observations):
                fingerprint = global_digest if ordinal % 2 == 0 else "old-catalogue"
                if ordinal < 2:
                    row.measurement_metadata = {"note": "preserved"}
                    normalized = db.get(
                        MeasurementNormalized,
                        row.normalized_measurement_id,
                        options=[defer(MeasurementNormalized.value_condition)],
                    )
                    record_normalization_unit_evidence(
                        normalized,
                        MetricMapping(id=uuid4(), is_confirmed=True),
                        metric,
                        catalogue_fingerprint=fingerprint,
                    )
                else:
                    review = dict(row.measurement_metadata[REVIEW_KEY])
                    review["catalogue_fingerprint"] = fingerprint
                    row.measurement_metadata = {REVIEW_KEY: review, "note": "preserved"}
            sample_id = uuid4()
            db.execute(insert(Sample).values(id=sample_id, run_id=run.id, sample_code="migration"))
            for ordinal in range(4):
                identity = uuid4()
                acquisition = create_manual_acquisition(db, run=run, entry_id=identity)
                result = AssayResult(
                    id=identity,
                    sample_id=sample_id,
                    run_id=run.id,
                    acquisition_id=acquisition.id,
                    observation_origin={"kind": "manual_entry", "entry_id": str(identity)},
                    measurement_type_id=metric.id,
                    measurement_type_version=1,
                    unit_id=unit.id,
                    canonical_unit_id=unit.id,
                    value_numeric=ordinal + 1,
                    canonical_value_numeric=ordinal + 1,
                    method=str(ordinal),
                )
                record_assay_unit_evidence(
                    result,
                    metric,
                    unit,
                    unit,
                    catalogue_fingerprint=global_digest if ordinal % 2 == 0 else "old-catalogue",
                )
                if ordinal >= 2:
                    review = {
                        **result.result_metadata[EVIDENCE_KEY],
                        "decision": "safe",
                        "manifest_digest": "a" * 64,
                        "declared_canonical_unit_id": str(unit.id),
                    }
                    result.result_metadata = {REVIEW_KEY: review}
                _insert_as_stored(db, result)
            db.commit()

        upgraded = _alembic(target, "upgrade", REVISION)
        assert upgraded.returncode == 0, upgraded.stderr
        with Session(engine) as db:
            fingerprints = _fingerprints_at_revision(db)
            reason = measurement_ineligibility_reason(
                Measurement, MeasurementNormalized, unit_fingerprints=fingerprints
            )
            rows = db.execute(
                select(Measurement.value_numeric, reason, Measurement.measurement_metadata)
                .join(
                    MeasurementNormalized,
                    Measurement.normalized_measurement_id == MeasurementNormalized.id,
                )
                .where(Measurement.run_id == run_id)
                .order_by(Measurement.time_hours)
            ).all()
            assert [(row[0], row[1]) for row in rows] == [
                (1, None),
                (2, "unit_evidence_unreviewed"),
                (3, None),
                (4, "unit_evidence_unreviewed"),
            ]
            assert [row[2]["note"] for row in rows] == ["preserved"] * 4
            assay_reason = assay_ineligibility_reason(AssayResult, unit_fingerprints=fingerprints)
            assert db.scalars(
                select(assay_reason)
                .where(AssayResult.run_id == run_id)
                .order_by(AssayResult.method)
            ).all() == [None, "unit_evidence_unreviewed", None, "unit_evidence_unreviewed"]
            db.execute(
                insert(MeasurementType).values(code="added_after_upgrade", name="New metric")
            )
            db.commit()

        downgraded = _alembic(target, "downgrade", PREVIOUS)
        assert downgraded.returncode == 0, downgraded.stderr
        with Session(engine) as db:
            global_digest = _whole_catalogue_digest(db)
            legacy = {
                str(metric_id): global_digest
                for metric_id in db.scalars(select(MeasurementType.id))
            }
            reason = measurement_ineligibility_reason(
                Measurement, MeasurementNormalized, unit_fingerprints=legacy
            )
            assert db.scalars(
                select(reason)
                .select_from(Measurement)
                .join(
                    MeasurementNormalized,
                    Measurement.normalized_measurement_id == MeasurementNormalized.id,
                )
                .where(Measurement.run_id == run_id)
                .order_by(Measurement.time_hours)
            ).all() == [None, "unit_evidence_unreviewed", None, "unit_evidence_unreviewed"]
            assert db.scalars(
                select(assay_ineligibility_reason(AssayResult, unit_fingerprints=legacy))
                .where(AssayResult.run_id == run_id)
                .order_by(AssayResult.method)
            ).all() == [None, "unit_evidence_unreviewed", None, "unit_evidence_unreviewed"]
    finally:
        engine.dispose()
