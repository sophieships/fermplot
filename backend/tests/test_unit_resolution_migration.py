"""Revision unit_resolution_20260904_01: states, aliases, and canonical assay values."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import create_engine, text

from app.db.test_database import reset_test_database

BACKEND_ROOT = Path(__file__).resolve().parents[1]
PREVIOUS_REVISION = "dup_ts_index_20260904_01"
STATE_REVISION = "unit_resolution_20260904_01"

WORKSPACE = "00000000-0000-4000-8000-000000000099"
RUN = "68900000-0000-4000-8000-0000000000b1"
SOURCE = "68900000-0000-4000-8000-0000000000b2"
JOB = "68900000-0000-4000-8000-0000000000b3"
SAMPLE = "68900000-0000-4000-8000-0000000000b4"
GRAMS_PER_LITER = "54205f96-bdcb-4cf4-87b7-405f5e89d5f3"
MILLIGRAMS_PER_LITER = "68900000-0000-4000-8000-0000000000c1"
MICROGRAMS_PER_LITER = "68900000-0000-4000-8000-0000000000c2"
RPM = "28524364-574b-4faf-8590-967bcca79077"
GLUCOSE = "68900000-0000-4000-8000-0000000000d1"
UNITLESS_METRIC = "68900000-0000-4000-8000-0000000000d2"
MAPPING_RESOLVED = "68900000-0000-4000-8000-0000000000e1"
MAPPING_DEFAULT = "68900000-0000-4000-8000-0000000000e2"
MAPPING_SUBSTITUTED = "68900000-0000-4000-8000-0000000000e3"
MAPPING_CONFIRMED = "68900000-0000-4000-8000-0000000000e4"
RAW_RESOLVED = "68900000-0000-4000-8000-0000000000f1"
RAW_DEFAULT = "68900000-0000-4000-8000-0000000000f2"
RAW_SUBSTITUTED = "68900000-0000-4000-8000-0000000000f3"
RAW_ORPHAN = "68900000-0000-4000-8000-0000000000f4"

_SEED_SQL = f"""
INSERT INTO units (id, symbol, name, unit_type, base_unit_id,
                   conversion_factor_numerator, conversion_factor_denominator)
VALUES ('{MILLIGRAMS_PER_LITER}', 'mg/L', 'milligrams per liter', 'concentration',
        '{GRAMS_PER_LITER}', 1, 1000),
       -- Spelled with Greek small letter mu (U+03BC), the spelling the catalog holds.
       ('{MICROGRAMS_PER_LITER}', 'μg/L', 'micrograms per liter', 'concentration',
        '{GRAMS_PER_LITER}', 1, 1000000);
INSERT INTO measurement_types (id, code, name, default_unit_id)
VALUES ('{GLUCOSE}', 'unit-migration-glucose', 'Glucose probe', '{GRAMS_PER_LITER}'),
       ('{UNITLESS_METRIC}', 'unit-migration-od', 'OD probe', NULL);
INSERT INTO runs (id, workspace_id, name, status)
VALUES ('{RUN}', '{WORKSPACE}', 'unit resolution run', 'completed');
INSERT INTO data_sources (id, workspace_id, run_id, source_type)
VALUES ('{SOURCE}', '{WORKSPACE}', '{RUN}', 'csv_upload');
INSERT INTO ingestion_jobs (id, data_source_id, status)
VALUES ('{JOB}', '{SOURCE}', 'completed');
INSERT INTO samples (id, run_id, sample_code, time_source)
VALUES ('{SAMPLE}', '{RUN}', 'S-1', 'manual');

INSERT INTO metric_mappings
    (id, data_source_id, column_name, measurement_type_id, unit_id, resolution_method,
     confidence)
VALUES
    ('{MAPPING_RESOLVED}', '{SOURCE}', 'Glucose (g/L)', '{GLUCOSE}', '{GRAMS_PER_LITER}',
     'exact', 100),
    ('{MAPPING_DEFAULT}', '{SOURCE}', 'Glucose', '{GLUCOSE}', '{GRAMS_PER_LITER}',
     'exact', 100),
    ('{MAPPING_SUBSTITUTED}', '{SOURCE}', 'Glucose (grams/L)', '{GLUCOSE}',
     '{GRAMS_PER_LITER}', 'exact', 100),
    (uuid_generate_v4(), '{SOURCE}', 'OD 600', '{UNITLESS_METRIC}', NULL, 'exact', 100),
    (uuid_generate_v4(), '{SOURCE}', 'Glucose (probe A)', '{GLUCOSE}', '{GRAMS_PER_LITER}',
     'exact', 100),
    (uuid_generate_v4(), '{SOURCE}', 'Temperature (°C)', NULL, NULL, 'exact', 100),
    -- Two parentheticals: the first is the one both the revision and `_extract_unit` read.
    (uuid_generate_v4(), '{SOURCE}', 'Temperature (probe A) (°C)', NULL, NULL,
     'exact', 100),
    -- The header spells the micro sign (U+00B5); the catalog spells Greek mu (U+03BC).
    (uuid_generate_v4(), '{SOURCE}', 'Glucose (µg/L)', '{GLUCOSE}', NULL, 'exact', 100);

-- A technician chose g/L for a header that resolves to nothing. The revision may not
-- undo that choice: nothing a downgrade or a reprocess could do would restore it.
INSERT INTO metric_mappings
    (id, data_source_id, column_name, measurement_type_id, unit_id, resolution_method,
     confidence, is_confirmed)
VALUES
    ('{MAPPING_CONFIRMED}', '{SOURCE}', 'Glucose confirmed (grams/L)', '{GLUCOSE}',
     '{GRAMS_PER_LITER}', 'manual', 100, true);

-- Normalized rows in the three shapes the pre-revision pipeline actually wrote: it set
-- `original_unit_id` to the mapping's unit for a real conversion, for an adopted default,
-- and for the #634 substitution alike.
INSERT INTO measurements_raw (id, job_id, data_source_id, row_index, column_name,
                              value_numeric)
VALUES
    ('{RAW_RESOLVED}', '{JOB}', '{SOURCE}', 0, 'Glucose (g/L)', 1.0),
    ('{RAW_DEFAULT}', '{JOB}', '{SOURCE}', 1, 'Glucose', 2.0),
    ('{RAW_SUBSTITUTED}', '{JOB}', '{SOURCE}', 2, 'Glucose (grams/L)', 3.0),
    ('{RAW_ORPHAN}', '{JOB}', '{SOURCE}', 3, 'Glucose (g/L)', 4.0);
INSERT INTO measurements_normalized
    (raw_measurement_id, job_id, data_source_id, measurement_type_id, metric_mapping_id,
     time_hours, unit_id, original_unit_id, value_numeric, quality)
VALUES
    ('{RAW_RESOLVED}', '{JOB}', '{SOURCE}', '{GLUCOSE}', '{MAPPING_RESOLVED}',
     0, '{GRAMS_PER_LITER}', '{GRAMS_PER_LITER}', 1.0, 'good'),
    ('{RAW_DEFAULT}', '{JOB}', '{SOURCE}', '{GLUCOSE}', '{MAPPING_DEFAULT}',
     1, '{GRAMS_PER_LITER}', '{GRAMS_PER_LITER}', 2.0, 'good'),
    ('{RAW_SUBSTITUTED}', '{JOB}', '{SOURCE}', '{GLUCOSE}', '{MAPPING_SUBSTITUTED}',
     2, '{GRAMS_PER_LITER}', '{GRAMS_PER_LITER}', 3.0, 'good'),
    ('{RAW_ORPHAN}', '{JOB}', '{SOURCE}', '{GLUCOSE}', NULL,
     3, '{GRAMS_PER_LITER}', NULL, 4.0, 'good');

INSERT INTO assay_results
    (sample_id, run_id, measurement_type_id, unit_id, value_numeric, quality)
VALUES
    ('{SAMPLE}', '{RUN}', '{GLUCOSE}', '{GRAMS_PER_LITER}', 4.2, 'good'),
    ('{SAMPLE}', '{RUN}', '{GLUCOSE}', '{MILLIGRAMS_PER_LITER}', 1000, 'good'),
    ('{SAMPLE}', '{RUN}', '{GLUCOSE}', '{RPM}', 150, 'good'),
    ('{SAMPLE}', '{RUN}', '{GLUCOSE}', '{GRAMS_PER_LITER}', 'NaN', 'suspect'),
    ('{SAMPLE}', '{RUN}', '{UNITLESS_METRIC}', '{GRAMS_PER_LITER}', 0.5, 'good');
"""


def _alembic(target, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "alembic", *arguments],
        cwd=BACKEND_ROOT,
        env=target.child_environment(),
        capture_output=True,
        text=True,
        check=False,
    )


def _prepared_target(guarded_database, suffix: str):
    target = guarded_database.for_sibling_database(
        f"{guarded_database.target.database}_{suffix}"
    )
    reset_test_database(target)
    previous = _alembic(target, "upgrade", PREVIOUS_REVISION)
    assert previous.returncode == 0, previous.stderr
    return target


@pytest.mark.integration
def test_upgrade_seeds_aliases_and_reconstructs_the_states_it_can(guarded_database):
    target = _prepared_target(guarded_database, "unit_resolution")
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(text(_SEED_SQL))

        head = _alembic(target, "upgrade", STATE_REVISION)
        assert head.returncode == 0, head.stderr

        with engine.connect() as connection:
            aliases = dict(
                connection.execute(
                    text(
                        "SELECT a.alias, u.symbol FROM unit_aliases a "
                        "JOIN units u ON u.id = a.unit_id"
                    )
                ).all()
            )
            assert aliases["°C"] == "C"
            assert aliases["μm"] == "um"
            assert aliases["mmol/L/hr"] == "mmol/L*hr"

            mappings = {
                row[0]: row[1:]
                for row in connection.execute(
                    text(
                        "SELECT m.column_name, m.unit_resolution, m.unit_symbol_raw, u.symbol "
                        "FROM metric_mappings m LEFT JOIN units u ON u.id = m.unit_id "
                        "WHERE m.data_source_id = :source"
                    ),
                    {"source": SOURCE},
                ).all()
            }
            assert mappings == {
                "Glucose (g/L)": ("resolved", "g/L", "g/L"),
                # No parenthetical, and yet a unit: the pre-revision pipeline adopted the
                # metric default.
                "Glucose": ("absent_default", None, "g/L"),
                "OD 600": ("absent", None, None),
                # The #634 substitution: a symbol that resolves to nothing keeps neither
                # the state nor the unit it was given.
                "Glucose (grams/L)": ("explicit_unresolved", "grams/L", None),
                "Glucose (probe A)": ("explicit_unresolved", "probe A", None),
                # Resolved through a seeded alias, in the same transaction that seeds it.
                "Temperature (°C)": ("resolved", "°C", "C"),
                # The first parenthetical, as `_extract_unit` reads it, not the trailing
                # one, which would have resolved through the °C alias.
                "Temperature (probe A) (°C)": ("explicit_unresolved", "probe A", None),
                # The micro sign folds onto Greek mu, so the header names the catalog's
                # μg/L and the mapping that carried no unit adopts it.
                "Glucose (µg/L)": ("resolved", "µg/L", "μg/L"),
                # A technician's confirmed choice survives a header that resolves to
                # nothing; an operator's resolution is a resolution.
                "Glucose confirmed (grams/L)": ("resolved", "grams/L", "g/L"),
            }

            not_a_number = connection.execute(
                text(
                    "SELECT canonical_value_numeric, canonical_unit_id FROM assay_results "
                    "WHERE value_numeric = 'NaN'::float8"
                )
            ).one()

            canonical = connection.execute(
                text(
                    "SELECT u.symbol, r.value_numeric, r.canonical_value_numeric, "
                    "c.symbol FROM assay_results r "
                    "LEFT JOIN units u ON u.id = r.unit_id "
                    "LEFT JOIN units c ON c.id = r.canonical_unit_id "
                    "WHERE r.run_id = :run AND r.measurement_type_id = :metric "
                    "AND r.value_numeric <> 'NaN'::float8 "
                    "ORDER BY r.value_numeric"
                ),
                {"run": RUN, "metric": GLUCOSE},
            ).all()

        assert canonical == [
            ("g/L", 4.2, 4.2, "g/L"),
            ("RPM", 150.0, None, None),
            ("mg/L", 1000.0, 1.0, "g/L"),
        ]
        # Already in the canonical unit, and still not copyable.
        assert not_a_number == (None, None)
    finally:
        engine.dispose()


@pytest.mark.integration
def test_an_analyte_without_a_canonical_unit_backfills_nothing(guarded_database):
    target = _prepared_target(guarded_database, "unit_resolution_nodefault")
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(text(_SEED_SQL))
        head = _alembic(target, "upgrade", STATE_REVISION)
        assert head.returncode == 0, head.stderr

        with engine.connect() as connection:
            row = connection.execute(
                text(
                    "SELECT canonical_value_numeric, canonical_unit_id FROM assay_results "
                    "WHERE measurement_type_id = :metric"
                ),
                {"metric": UNITLESS_METRIC},
            ).one()
        assert row == (None, None)
    finally:
        engine.dispose()


@pytest.mark.integration
def test_a_confirmed_mapping_keeps_the_unit_an_operator_chose(guarded_database):
    target = _prepared_target(guarded_database, "unit_resolution_confirmed")
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(text(_SEED_SQL))
        head = _alembic(target, "upgrade", STATE_REVISION)
        assert head.returncode == 0, head.stderr

        with engine.connect() as connection:
            rows = {
                row[0]: row[1:]
                for row in connection.execute(
                    text(
                        "SELECT m.column_name, m.is_confirmed, m.unit_resolution, "
                        "m.unit_symbol_raw, u.symbol "
                        "FROM metric_mappings m LEFT JOIN units u ON u.id = m.unit_id "
                        "WHERE m.id = :confirmed OR m.id = :unconfirmed"
                    ),
                    {"confirmed": MAPPING_CONFIRMED, "unconfirmed": MAPPING_SUBSTITUTED},
                ).all()
            }

        assert rows == {
            "Glucose confirmed (grams/L)": (True, "resolved", "grams/L", "g/L"),
            "Glucose (grams/L)": (False, "explicit_unresolved", "grams/L", None),
        }
    finally:
        engine.dispose()


@pytest.mark.integration
def test_downgrade_removes_everything_the_revision_added(guarded_database):
    target = _prepared_target(guarded_database, "unit_resolution_down")
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(text(_SEED_SQL))
        assert _alembic(target, "upgrade", STATE_REVISION).returncode == 0
        down = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert down.returncode == 0, down.stderr

        with engine.connect() as connection:
            assert (
                connection.execute(
                    text("SELECT to_regclass('public.unit_aliases')")
                ).scalar()
                is None
            )
            assert (
                connection.execute(
                    text(
                        "SELECT count(*) FROM information_schema.columns "
                        "WHERE table_name = 'assay_results' "
                        "AND column_name = 'canonical_value_numeric'"
                    )
                ).scalar_one()
                == 0
            )
            # The rows the revision read are untouched by adding and dropping its columns.
            assert (
                connection.execute(
                    text("SELECT count(*) FROM assay_results WHERE run_id = :run"),
                    {"run": RUN},
                ).scalar_one()
                == 5
            )
    finally:
        engine.dispose()


@pytest.mark.integration
def test_a_normalized_row_takes_the_state_of_its_mapping(guarded_database):
    target = _prepared_target(guarded_database, "unit_resolution_normalized")
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(text(_SEED_SQL))
        head = _alembic(target, "upgrade", STATE_REVISION)
        assert head.returncode == 0, head.stderr

        with engine.connect() as connection:
            rows = dict(
                connection.execute(
                    text(
                        "SELECT r.column_name || '#' || r.row_index, n.unit_resolution "
                        "FROM measurements_normalized n "
                        "JOIN measurements_raw r ON r.id = n.raw_measurement_id "
                        "WHERE n.data_source_id = :source"
                    ),
                    {"source": SOURCE},
                ).all()
            )
            substituted = connection.execute(
                text(
                    "SELECT unit_id, value_numeric FROM measurements_normalized "
                    "WHERE raw_measurement_id = :raw"
                ),
                {"raw": RAW_SUBSTITUTED},
            ).one()

        assert rows == {
            "Glucose (g/L)#0": "resolved",
            "Glucose#1": "absent_default",
            "Glucose (grams/L)#2": "explicit_unresolved",
            # No mapping to read: the row's own columns are all there is.
            "Glucose (g/L)#3": "absent_default",
        }
        # The revision labels the row and changes nothing else about it.
        assert substituted == (UUID(GRAMS_PER_LITER), 3.0)
    finally:
        engine.dispose()
