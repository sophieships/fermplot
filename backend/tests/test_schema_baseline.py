"""Permanent invariants of the frozen schema baseline and the append-only history after it."""

from __future__ import annotations

import hashlib
import re
import subprocess
import sys
from pathlib import Path

import pytest
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from app.db.test_database import reset_test_database
from app.db.workspace_readiness import REQUIRED_REVISION, assert_workspace_schema_ready
from app.models.domain import Unit
from tests.migration_fixtures import _alembic, alembic_config, prepared_target

pytestmark = pytest.mark.core

BACKEND_ROOT = Path(__file__).resolve().parents[1]
BASELINE_ROOT = BACKEND_ROOT / "alembic" / "baseline"
FROZEN_BASELINE_REVISION = "pre_user_20260827_01"
# The baseline is immutable: SHA-256 digests of the files as frozen on 2026-08-27 (tag
# schema-baseline-pre_user_20260827_01). A schema change is a new revision file.
FROZEN_BASELINE_DIGESTS = {
    "schema.sql": "625395f642320fa27ece75e89e6d2964828cb04fb5ab181a0249e0c194347d74",
    "structural_rows.sql": "53ad81f4333391fc2f0c6f4a4d179a917e9b90f194067a417c2051435e3a45c1",
}
_UNIT_INSERT = re.compile(r"INSERT INTO public\.units \([^)]*\) VALUES \('[^']*', '([^']*)'")


def _script_directory() -> ScriptDirectory:
    return ScriptDirectory.from_config(alembic_config("postgresql+psycopg://unused/unused"))


def test_frozen_baseline_files_are_unchanged():
    for name, expected in FROZEN_BASELINE_DIGESTS.items():
        digest = hashlib.sha256((BASELINE_ROOT / name).read_bytes()).hexdigest()
        assert digest == expected, (
            f"alembic/baseline/{name} changed. The frozen baseline is immutable: revert "
            "the edit and express the schema change as a new revision that revises "
            f"{FROZEN_BASELINE_REVISION}."
        )


def test_history_is_a_single_line_rooted_at_the_frozen_baseline():
    """A merge revision's tuple ``down_revision`` would leave its second parent unvisited."""
    script = _script_directory()
    all_revisions = {rev.revision for rev in script.walk_revisions()}

    assert list(script.get_heads()) == [REQUIRED_REVISION]
    chain = []
    current = REQUIRED_REVISION
    while current is not None:
        chain.append(current)
        down = script.get_revision(current).down_revision
        assert down is None or isinstance(down, str), f"{current} is a merge revision"
        current = down
    assert chain[-1] == FROZEN_BASELINE_REVISION
    assert set(chain) == all_revisions and len(chain) == len(all_revisions)


def test_alembic_heads_loads_without_the_application_or_database_url(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    heads = subprocess.run(
        [sys.executable, "-I", "-m", "alembic", "heads"],
        cwd=BACKEND_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert heads.returncode == 0, heads.stderr
    assert len(heads.stdout.splitlines()) == 1


def test_seeded_unit_symbols_fit_the_modelled_column():
    limit = Unit.__table__.c.symbol.type.length
    symbols = _UNIT_INSERT.findall((BASELINE_ROOT / "structural_rows.sql").read_text())

    assert symbols, f"no unit INSERTs found in {BASELINE_ROOT / 'structural_rows.sql'}"
    oversized = [symbol for symbol in symbols if len(symbol) > limit]
    assert not oversized, f"unit symbols exceed Unit.symbol's {limit}-character column: {oversized}"


STRUCTURAL_ROW_KEYS = {
    "units": "symbol",
    "roles": "name",
    "workspaces": "slug",
    "system_settings": "key",
}


def _structural_rows(connection) -> dict[str, set]:
    return {
        table: set(connection.execute(text(f"SELECT {column} FROM {table}")).scalars())
        for table, column in STRUCTURAL_ROW_KEYS.items()
    }


@pytest.mark.integration
def test_metric_alternative_names_and_titer_roles_round_trip(guarded_database):
    previous = "analyser_metrics_20261209_01"
    target = prepared_target(guarded_database, "metric_defaults", previous)
    engine = create_engine(target.migration_database_url)
    metrics = text("""
        SELECT code, analysis_role, alternative_names FROM measurement_types
        WHERE code IN ('product_active_titer', 'product_cell_content', 'product_mass_fraction')
        ORDER BY code
    """)
    try:
        with engine.begin() as connection:
            connection.execute(
                text("""
                UPDATE measurement_types SET analysis_role = 'peak',
                    alternative_names = '["Cell-bound product"]'::jsonb
                WHERE code = 'product_cell_content'
            """)
            )
            connection.execute(
                text("""
                UPDATE measurement_types SET alternative_names = 'null'::jsonb
                WHERE code = 'product_mass_fraction'
            """)
            )

        upgraded = _alembic(target, "upgrade", "metric_titer_defaults_20261209")
        assert upgraded.returncode == 0, upgraded.stderr
        with engine.begin() as connection:
            assert connection.execute(metrics).all() == [
                ("product_active_titer", "product", []),
                ("product_cell_content", "peak", ["Cell-bound product"]),
                ("product_mass_fraction", "product", []),
            ]
            assert (
                connection.scalar(
                    text("""
                INSERT INTO measurement_types (code, name) VALUES ('alias_default', 'Alias default')
                RETURNING alternative_names
            """)
                )
                == []
            )
        with pytest.raises(IntegrityError, match="alternative_names"), engine.begin() as connection:
            connection.execute(
                text("""
                INSERT INTO measurement_types (code, name, alternative_names)
                VALUES ('null_aliases', 'Null aliases', NULL)
            """)
            )

        rolled_back = _alembic(target, "downgrade", previous)
        assert rolled_back.returncode == 0, rolled_back.stderr
        with engine.begin() as connection:
            assert connection.execute(metrics).all() == [
                ("product_active_titer", None, []),
                ("product_cell_content", "peak", ["Cell-bound product"]),
                ("product_mass_fraction", None, []),
            ]
            assert (
                connection.scalar(
                    text("""
                INSERT INTO measurement_types (code, name) VALUES ('alias_previous', 'Alias previous')
                RETURNING alternative_names
            """)
                )
                is None
            )
    finally:
        engine.dispose()


@pytest.mark.integration
def test_frozen_baseline_upgrades_to_head_without_losing_its_rows(guarded_database):
    target = prepared_target(guarded_database, "forward", FROZEN_BASELINE_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            baseline_rows = _structural_rows(connection)
            workspace_id = connection.execute(
                text("SELECT id FROM workspaces ORDER BY slug LIMIT 1")
            ).scalar_one()
            existing_run_id = connection.execute(
                text(
                    """
                    INSERT INTO runs (workspace_id, name)
                    VALUES (:workspace_id, 'Pre-revision run')
                    RETURNING id
                    """
                ),
                {"workspace_id": workspace_id},
            ).scalar_one()
        assert all(baseline_rows.values())

        head = _alembic(target, "upgrade", "head")
        assert head.returncode == 0, head.stderr
        check = _alembic(target, "check")
        assert check.returncode == 0, check.stdout + check.stderr
        with engine.connect() as connection:
            assert_workspace_schema_ready(connection)
            head_rows = _structural_rows(connection)
            column = connection.execute(
                text(
                    """
                    SELECT data_type, is_nullable, column_default
                    FROM information_schema.columns
                    WHERE table_schema = 'public'
                      AND table_name = 'runs'
                      AND column_name = 'data_revision'
                    """
                )
            ).one()
            existing_revision = connection.execute(
                text("SELECT data_revision FROM runs WHERE id = :run_id"),
                {"run_id": existing_run_id},
            ).scalar_one()
            check_definition = connection.execute(
                text(
                    """
                    SELECT pg_get_constraintdef(oid)
                    FROM pg_constraint
                    WHERE conname = 'chk_runs_data_revision_nonnegative'
                      AND conrelid = 'public.runs'::regclass
                    """
                )
            ).scalar_one()
        for table, rows in baseline_rows.items():
            lost = rows - head_rows[table]
            assert not lost, f"{table} lost structural rows: {lost}"

        assert tuple(column) == ("bigint", "NO", "0")
        assert existing_revision == 0
        assert "data_revision >= 0" in check_definition

        with engine.begin() as connection:
            new_revision = connection.execute(
                text(
                    """
                    INSERT INTO runs (workspace_id, name)
                    VALUES (:workspace_id, 'Post-revision run')
                    RETURNING data_revision
                    """
                ),
                {"workspace_id": workspace_id},
            ).scalar_one()
        assert new_revision == 0

        with pytest.raises(IntegrityError) as null_error:
            with engine.begin() as connection:
                connection.execute(
                    text(
                        """
                        INSERT INTO runs (workspace_id, name, data_revision)
                        VALUES (:workspace_id, 'Null revision run', NULL)
                        """
                    ),
                    {"workspace_id": workspace_id},
                )
        assert null_error.value.orig.sqlstate == "23502"

        with pytest.raises(IntegrityError) as negative_error:
            with engine.begin() as connection:
                connection.execute(
                    text(
                        """
                        INSERT INTO runs (workspace_id, name, data_revision)
                        VALUES (:workspace_id, 'Negative revision run', -1)
                        """
                    ),
                    {"workspace_id": workspace_id},
                )
        assert negative_error.value.orig.sqlstate == "23514"
        assert (
            negative_error.value.orig.diag.constraint_name == "chk_runs_data_revision_nonnegative"
        )

        with engine.connect() as connection:
            legacy_tables = (
                connection.execute(
                    text(
                        """
                    SELECT tablename FROM pg_tables
                    WHERE schemaname = 'public'
                      AND tablename IN ('measurements_raw', 'measurements_normalized', 'measurements')
                    """
                    )
                )
                .scalars()
                .all()
            )
            assert legacy_tables == []
            assay_measurement_col = (
                connection.execute(
                    text(
                        """
                    SELECT column_name FROM information_schema.columns
                    WHERE table_schema = 'public'
                      AND table_name = 'assay_results'
                      AND column_name = 'measurement_id'
                    """
                    )
                )
                .scalars()
                .all()
            )
            assert assay_measurement_col == []
            kept_functions = set(
                connection.execute(
                    text(
                        """
                        SELECT proname FROM pg_proc
                        WHERE pronamespace = 'public'::regnamespace
                          AND proname IN (
                              'fermplot_keep_lineage_identity',
                              'fermplot_validation_flags_are_valid',
                              'fermplot_check_curated_acquisition',
                              'fermplot_check_curated_measurement_lineage',
                              'fermplot_check_normalized_acquisition',
                              'fermplot_check_normalized_measurement_lineage',
                              'fermplot_keep_normalized_mapping_identity',
                              'fermplot_check_raw_acquisition',
                              'fermplot_check_raw_measurement_lineage'
                          )
                        """
                    )
                ).scalars()
            )
            assert kept_functions == {
                "fermplot_keep_lineage_identity",
                "fermplot_validation_flags_are_valid",
            }
    finally:
        engine.dispose()


@pytest.mark.integration
def test_drop_measurement_row_tables_refuses_downgrade(guarded_database):
    target = prepared_target(
        guarded_database, "drop_rows_downgrade", "drop_measurement_rows_20261228"
    )
    downgraded = _alembic(target, "downgrade", "-1")
    assert downgraded.returncode != 0
    assert "Dropped measurement row tables cannot be reconstructed" in downgraded.stderr


@pytest.mark.integration
def test_drop_measurement_row_tables_refuses_unresolved_assay_measurement_id(guarded_database):
    target = prepared_target(
        guarded_database, "drop_rows_assay_guard", "audit_export_action_20261228"
    )
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            workspace_id = connection.execute(
                text("SELECT id FROM workspaces ORDER BY slug LIMIT 1")
            ).scalar_one()
            metric_id = connection.execute(
                text("SELECT id FROM measurement_types ORDER BY code LIMIT 1")
            ).scalar_one()
            run_id = connection.execute(
                text(
                    "INSERT INTO runs (workspace_id, name) VALUES (:ws, 'Unresolved assay run') "
                    "RETURNING id"
                ),
                {"ws": workspace_id},
            ).scalar_one()
            sample_id = connection.execute(
                text(
                    "INSERT INTO samples (run_id, sample_code, sample_time_hours) "
                    "VALUES (:run_id, 'S1', 1.0) RETURNING id"
                ),
                {"run_id": run_id},
            ).scalar_one()
            source_id = connection.execute(
                text(
                    "INSERT INTO data_sources "
                    "(workspace_id, run_id, source_kind, source_type, source_name, checksum) "
                    "VALUES (:ws, :run_id, 'timeseries', 'csv_upload', 'raw.csv', :checksum) "
                    "RETURNING id"
                ),
                {"ws": workspace_id, "run_id": run_id, "checksum": "a" * 64},
            ).scalar_one()
            job_id = connection.execute(
                text(
                    "INSERT INTO ingestion_jobs (data_source_id, status, completed_at) "
                    "VALUES (:source_id, 'completed', CURRENT_TIMESTAMP) RETURNING id"
                ),
                {"source_id": source_id},
            ).scalar_one()
            raw_id = connection.execute(
                text(
                    "INSERT INTO measurements_raw "
                    "(data_source_id, ingestion_job_id, row_index, column_name, raw_value) "
                    "VALUES (:source_id, :job_id, 0, 'DO', '10.0') RETURNING id"
                ),
                {"source_id": source_id, "job_id": job_id},
            ).scalar_one()
            norm_id = connection.execute(
                text(
                    "INSERT INTO measurements_normalized "
                    "(raw_measurement_id, data_source_id, ingestion_job_id, "
                    "measurement_type_id, time_hours, value_numeric) "
                    "VALUES (:raw_id, :source_id, :job_id, :metric_id, 1.0, 10.0) RETURNING id"
                ),
                {
                    "raw_id": raw_id,
                    "source_id": source_id,
                    "job_id": job_id,
                    "metric_id": metric_id,
                },
            ).scalar_one()
            measurement_id = connection.execute(
                text(
                    "INSERT INTO measurements "
                    "(workspace_id, run_id, data_source_id, ingestion_job_id, "
                    "normalized_measurement_id, measurement_type_id, time_hours, value_numeric) "
                    "VALUES (:ws, :run_id, :source_id, :job_id, :norm_id, :metric_id, 1.0, 10.0) "
                    "RETURNING id"
                ),
                {
                    "ws": workspace_id,
                    "run_id": run_id,
                    "source_id": source_id,
                    "job_id": job_id,
                    "norm_id": norm_id,
                    "metric_id": metric_id,
                },
            ).scalar_one()
            connection.execute(
                text(
                    "INSERT INTO assay_results "
                    "(run_id, sample_id, measurement_type_id, measurement_id, value_numeric) "
                    "VALUES (:run_id, :sample_id, :metric_id, :measurement_id, 10.0)"
                ),
                {
                    "run_id": run_id,
                    "sample_id": sample_id,
                    "metric_id": metric_id,
                    "measurement_id": measurement_id,
                },
            )

        refused = _alembic(target, "upgrade", "drop_measurement_rows_20261228")
        assert refused.returncode != 0
        assert "assay_results row with measurement_id lacks a timeseries source_cell origin" in (
            refused.stderr
        )
    finally:
        engine.dispose()


@pytest.mark.integration
def test_unknown_revision_is_refused_with_the_history_rule(guarded_database):
    stale = guarded_database.for_sibling_database(f"{guarded_database.target.database}_stale")
    reset_test_database(stale)
    engine = create_engine(stale.migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL PRIMARY KEY)")
            )
            connection.execute(text("INSERT INTO alembic_version VALUES ('not_a_known_revision')"))
        completed = _alembic(stale, "upgrade", "head")
        assert completed.returncode != 0
        assert "revision this checkout does not know" in completed.stderr
        assert "append-only" in completed.stderr
    finally:
        engine.dispose()
