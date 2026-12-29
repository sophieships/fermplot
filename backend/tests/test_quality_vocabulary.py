"""Integration coverage for the locked measurement quality and validation-flag vocabulary."""

import json
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType
from tests.upload_fixtures import ingested_channel_source, measurement_channel

pytestmark = pytest.mark.integration
LEGACY_QUARANTINE_ID = UUID("00000000-0000-4000-8000-000000000099")


def test_channel_quality_codes_accept_valid_and_reject_out_of_range(guarded_database):
    engine = sa.create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            metric = MeasurementType(
                id=uuid4(), code=f"qual-{uuid4().hex[:8]}", name="Quality test"
            )
            db.add(metric)
            db.flush()
            for quality in (None, [0, 1, 2], [1, 1, 1], [2, 2, 2]):
                lineage = ingested_channel_source(db, LEGACY_QUARANTINE_ID)
                db.add(measurement_channel(lineage, metric.id, quality=quality))
            db.commit()

            for invalid_quality in ([0, 0, 0], [0, 3, 0]):
                lineage = ingested_channel_source(db, LEGACY_QUARANTINE_ID)
                db.commit()
                db.add(measurement_channel(lineage, metric.id, quality=invalid_quality))
                with pytest.raises(IntegrityError) as exc_info:
                    db.flush()
                diag = getattr(exc_info.value.orig, "diag", None)
                assert getattr(diag, "constraint_name", None) == "chk_measurement_channels_quality"
                db.rollback()
    finally:
        engine.dispose()


def test_validation_flags_function_enforces_flag_shape(guarded_database):
    engine = sa.create_engine(guarded_database.migration_database_url)
    try:
        with engine.connect() as conn:
            assert conn.execute(
                text("SELECT fermplot_validation_flags_are_valid(NULL)")
            ).scalar_one()
            assert conn.execute(
                text("SELECT fermplot_validation_flags_are_valid('[]'::jsonb)")
            ).scalar_one()
            assert conn.execute(
                text("SELECT fermplot_validation_flags_are_valid(CAST(:flags AS jsonb))"),
                {
                    "flags": json.dumps(
                        [
                            {
                                "rule": "above_range",
                                "severity": "warn",
                                "message": "Above range",
                                "params": {},
                            }
                        ]
                    )
                },
            ).scalar_one()
            assert not conn.execute(
                text("SELECT fermplot_validation_flags_are_valid(CAST(:flags AS jsonb))"),
                {
                    "flags": json.dumps(
                        [
                            {
                                "rule": "above_range",
                                "severity": "warning",
                                "message": "Bad severity",
                                "params": {},
                            }
                        ]
                    )
                },
            ).scalar_one()
            assert not conn.execute(
                text("SELECT fermplot_validation_flags_are_valid(CAST(:flags AS jsonb))"),
                {"flags": json.dumps({"above_range": {"value": 100.0, "max": 50.0}})},
            ).scalar_one()
    finally:
        engine.dispose()
