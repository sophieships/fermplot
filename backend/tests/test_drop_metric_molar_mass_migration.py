"""Revision drop_molar_mass_20261127_01 drops molar_mass without staling recorded unit evidence."""

import json
from uuid import uuid4

import pytest
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session

from app.core.digests import ASCII_COMPACT_STR, canonical_digest
from app.models.domain import MeasurementChannel
from app.services.scientific_catalog import _conversion_trees
from tests.migration_fixtures import _alembic, alembic_config, prepared_target
from tests.upload_fixtures import ingested_channel_source, measurement_channel

pytestmark = pytest.mark.integration

_FIELDS = (
    "id",
    "code",
    "default_unit_id",
    "data_type",
    "method",
    "basis",
    "wavelength",
    "assay_type",
)
_STALE = "f" * 64


def _revisions(target) -> tuple[str, str]:
    scripts = ScriptDirectory.from_config(alembic_config(target.migration_database_url))
    (script,) = [
        script
        for script in scripts.walk_revisions()
        if script.path.endswith("_drop_metric_molar_mass.py")
    ]
    return script.revision, script.down_revision


def _metric(connection, code: str, molar_mass: float | None, unit_id) -> str:
    return str(
        connection.execute(
            text(
                "INSERT INTO measurement_types (code, name, default_unit_id, molar_mass) "
                "VALUES (:code, :code, :unit_id, :molar_mass) RETURNING id"
            ),
            {"code": code, "unit_id": unit_id, "molar_mass": molar_mass},
        ).scalar_one()
    )


def _fingerprint(db: Session, metric_id: str, *extra: str) -> str:
    """Hash a metric as the catalogue did at this revision, from the columns it had then."""
    row = dict(
        db.execute(
            text(f"SELECT {', '.join((*_FIELDS, *extra))} FROM measurement_types WHERE id = :id"),
            {"id": metric_id},
        )
        .mappings()
        .one()
    )
    tree = _conversion_trees(db)[row["default_unit_id"]]
    return canonical_digest({"measurement_types": [row], "units": tree}, ASCII_COMPACT_STR)


def _review(fingerprint: str) -> dict:
    return {
        "schema_version": 2,
        "groups": [
            {"catalogue_fingerprint": fingerprint, "rows": [[0, 1]], "decision": "safe"},
            {"catalogue_fingerprint": _STALE, "rows": [[2, 2]], "decision": "safe"},
            "not a group",
        ],
    }


def _recorded(db: Session, channel_id) -> tuple[str, list]:
    channel = db.get_one(MeasurementChannel, channel_id)
    db.refresh(channel)
    groups = channel.unit_review["groups"]
    return channel.unit_evidence["catalogue_fingerprint"], [
        group["catalogue_fingerprint"] if isinstance(group, dict) else group for group in groups
    ]


def test_upgrade_keeps_evidence_current_and_downgrade_restores_it(guarded_database):
    revision, previous = _revisions(guarded_database)
    target = prepared_target(guarded_database, "molar_mass", previous)
    engine = create_engine(target.migration_database_url)
    try:
        with Session(engine) as db:
            unit_id = db.execute(text("SELECT id FROM units ORDER BY id LIMIT 1")).scalar_one()
            workspace_id = db.execute(
                text("SELECT id FROM workspaces ORDER BY id LIMIT 1")
            ).scalar_one()
            glucose = _metric(db, "probe_glucose", 180.16, unit_id)
            current = _fingerprint(db, glucose, "molar_mass")
            lineage = ingested_channel_source(db, workspace_id)
            channel = measurement_channel(
                lineage,
                glucose,
                unit_evidence={"schema_version": 1, "catalogue_fingerprint": current},
                unit_review=_review(current),
            )
            db.add(channel)
            db.commit()
            channel_id = channel.id

        upgrade = _alembic(target, "upgrade", revision)
        assert upgrade.returncode == 0, upgrade.stderr

        with Session(engine) as db:
            fresh = _fingerprint(db, glucose)
            assert fresh != current
            assert _recorded(db, channel_id) == (fresh, [fresh, _STALE, "not a group"])
        assert "molar_mass" not in {
            column["name"] for column in inspect(engine).get_columns("measurement_types")
        }

        downgrade = _alembic(target, "downgrade", previous)
        assert downgrade.returncode == 0, downgrade.stderr

        with Session(engine) as db:
            restored = _fingerprint(db, glucose, "molar_mass")
            assert _recorded(db, channel_id) == (restored, [restored, _STALE, "not a group"])
            assert (
                db.execute(
                    text("SELECT molar_mass FROM measurement_types WHERE id = :id"), {"id": glucose}
                ).scalar_one()
                is None
            )
    finally:
        engine.dispose()


_ASSAY_LINEAGE = (
    "INSERT INTO runs (id, workspace_id, name) "
    "SELECT :run, id, 'Molar mass migration' FROM workspaces ORDER BY slug LIMIT 1;"
    "INSERT INTO samples (id, run_id, sample_code, sample_time_hours) "
    "VALUES (:sample, :run, 'S-1', 0)"
)
_ASSAY = (
    "INSERT INTO assay_results (id, sample_id, run_id, measurement_type_id, value_numeric, "
    "metadata) VALUES (:id, :sample, :run, :metric, 1.0, CAST(:metadata AS jsonb))"
)


def _assay_metadata(engine) -> dict:
    with engine.connect() as connection:
        return dict(connection.execute(text("SELECT id, metadata FROM assay_results")).all())


def _fingerprinted(fingerprint: str) -> dict:
    return {
        "scientific_unit_evidence": {"schema_version": 1, "catalogue_fingerprint": fingerprint},
        "scientific_unit_review": {"decision": "safe", "catalogue_fingerprint": fingerprint},
        "note": "kept",
    }


def test_assay_fingerprints_move_both_ways_and_other_shapes_pass_through(guarded_database):
    revision, previous = _revisions(guarded_database)
    target = prepared_target(guarded_database, "molar_mass_assays", previous)
    engine = create_engine(target.migration_database_url)
    try:
        ids = {"run": uuid4(), "sample": uuid4()}
        with Session(engine) as db:
            unit_id = db.execute(text("SELECT id FROM units ORDER BY id LIMIT 1")).scalar_one()
            metric = _metric(db, "probe_assay", 180.16, unit_id)
            current = _fingerprint(db, metric, "molar_mass")
            for statement in _ASSAY_LINEAGE.split(";"):
                db.execute(text(statement), ids)
            shapes = {
                "current": _fingerprinted(current),
                "stale": _fingerprinted(_STALE),
                "array": {"scientific_unit_evidence": [current]},
                "scalar": {"scientific_unit_evidence": current, "scientific_unit_review": 7},
                "json_null": {"scientific_unit_evidence": None},
                "top_array": [current],
                "top_null": None,
            }
            rows = {}
            for name, metadata in shapes.items():
                rows[name] = uuid4()
                db.execute(
                    text(_ASSAY),
                    {
                        **ids,
                        "id": rows[name],
                        "metric": metric,
                        "metadata": json.dumps(metadata),
                    },
                )
            db.commit()
        untouched = {name: shapes[name] for name in shapes if name != "current"}

        upgrade = _alembic(target, "upgrade", revision)
        assert upgrade.returncode == 0, upgrade.stderr

        with Session(engine) as db:
            fresh = _fingerprint(db, metric)
        assert fresh != current
        stored = _assay_metadata(engine)
        assert stored[rows["current"]] == _fingerprinted(fresh)
        assert {name: stored[rows[name]] for name in untouched} == untouched

        downgrade = _alembic(target, "downgrade", previous)
        assert downgrade.returncode == 0, downgrade.stderr

        with Session(engine) as db:
            restored = _fingerprint(db, metric, "molar_mass")
        stored = _assay_metadata(engine)
        assert stored[rows["current"]] == _fingerprinted(restored)
        assert {name: stored[rows[name]] for name in untouched} == untouched
    finally:
        engine.dispose()
