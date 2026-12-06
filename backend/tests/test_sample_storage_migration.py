"""Add, remove and re-add sample storage and pH buffers without rewriting the original data."""

import json
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from tests.migration_fixtures import _alembic, prepared_target

pytestmark = pytest.mark.integration


def test_storage_and_ph_migration_round_trip_preserves_existing_data(guarded_database):
    previous = "initial_charges_20261206_01"
    target = prepared_target(guarded_database, "sample_storage", previous)
    engine = create_engine(target.migration_database_url)
    ids = {"run": uuid4(), "sample": uuid4()}
    try:
        with engine.begin() as db:
            db.execute(
                text(
                    "INSERT INTO runs (id, workspace_id, name) "
                    "SELECT :run, id, 'Run with a stored sample' FROM workspaces LIMIT 1"
                ),
                ids,
            )
            db.execute(
                text(
                    "INSERT INTO samples (id, run_id, sample_code, volume_ml) "
                    "VALUES (:sample, :run, 'S-1', 60)"
                ),
                ids,
            )
        for cycle in range(2):
            upgrade = _alembic(target, "upgrade", "head")
            assert upgrade.returncode == 0, upgrade.stderr
            read = text(
                "SELECT sample_code, volume_ml, storage_condition, ph_calibration_buffers "
                "FROM samples JOIN runs ON runs.id = samples.run_id WHERE samples.id = :sample"
            )
            assert_storage = text(
                "UPDATE samples SET storage_condition = CAST(:storage AS jsonb) WHERE id = :sample"
            )
            label = {"label": "room temperature"}
            with engine.begin() as db:
                assert db.execute(read, ids).one() == ("S-1", 60, None, None)
                db.execute(assert_storage, {**ids, "storage": json.dumps(label)})
                db.execute(
                    text(
                        "UPDATE runs SET ph_calibration_buffers = ARRAY[4.01, 10.01] WHERE id = :run"
                    ),
                    ids,
                )
                assert db.execute(read, ids).one() == (
                    "S-1",
                    60,
                    label,
                    [Decimal("4.01"), Decimal("10.01")],
                )
            for invalid in (
                {"label": "cold", "temperature_c": 4, "origin": "measured"},
                {"temperature_c": 4},
                {"origin": "lab_preset"},
            ):
                with pytest.raises(IntegrityError), engine.begin() as db:
                    db.execute(assert_storage, {**ids, "storage": json.dumps(invalid)})
            if cycle == 0:
                downgrade = _alembic(target, "downgrade", previous)
                assert downgrade.returncode == 0, downgrade.stderr
    finally:
        engine.dispose()
