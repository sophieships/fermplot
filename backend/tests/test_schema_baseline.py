"""Permanent invariants of the frozen schema baseline and the append-only history after it."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from app.core.source_interpretation import SourceInterpretation
from app.db.test_database import reset_test_database
from app.db.workspace_readiness import REQUIRED_REVISION, assert_workspace_schema_ready
from app.models.domain import Unit

BACKEND_ROOT = Path(__file__).resolve().parents[1]
BASELINE_ROOT = BACKEND_ROOT / "alembic" / "baseline"
FROZEN_BASELINE_REVISION = "pre_user_20260827_01"
# The baseline is immutable: these are the SHA-256 digests of the files as frozen on
# 2026-08-27 (git tag schema-baseline-pre_user_20260827_01). They are never updated;
# a schema change is a new revision file that revises the baseline.
FROZEN_BASELINE_DIGESTS = {
    "schema.sql": "625395f642320fa27ece75e89e6d2964828cb04fb5ab181a0249e0c194347d74",
    "structural_rows.sql": "53ad81f4333391fc2f0c6f4a4d179a917e9b90f194067a417c2051435e3a45c1",
}
_UNIT_INSERT = re.compile(r"INSERT INTO public\.units \([^)]*\) VALUES \('[^']*', '([^']*)'")


def _config(database_url: str) -> Config:
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", database_url)
    return config


def _script_directory() -> ScriptDirectory:
    return ScriptDirectory.from_config(_config("postgresql+psycopg://unused/unused"))


def test_frozen_baseline_files_are_unchanged():
    """The baseline replays exactly what beta was built from; it must never be edited."""
    for name, expected in FROZEN_BASELINE_DIGESTS.items():
        digest = hashlib.sha256((BASELINE_ROOT / name).read_bytes()).hexdigest()
        assert digest == expected, (
            f"alembic/baseline/{name} changed. The frozen baseline is immutable: revert "
            "the edit and express the schema change as a new revision that revises "
            f"{FROZEN_BASELINE_REVISION}."
        )


def test_history_is_a_single_line_rooted_at_the_frozen_baseline():
    """One head, and walking down_revision from it visits every revision exactly once.

    A branch-and-merge history also has one root and one head; a merge revision has a
    tuple for ``down_revision`` and would leave its second parent unvisited here.
    """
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


def test_seeded_unit_symbols_fit_the_modelled_column():
    """Every seeded unit symbol must fit the width the Unit model declares.

    The structural rows are literal SQL, so a symbol longer than the modelled column
    only fails when a database is actually built.
    """
    limit = Unit.__table__.c.symbol.type.length
    symbols = _UNIT_INSERT.findall((BASELINE_ROOT / "structural_rows.sql").read_text())

    assert symbols, f"no unit INSERTs found in {BASELINE_ROOT / 'structural_rows.sql'}"
    oversized = [symbol for symbol in symbols if len(symbol) > limit]
    assert not oversized, f"unit symbols exceed Unit.symbol's {limit}-character column: {oversized}"


@pytest.mark.integration
def test_head_is_ready_and_has_no_modeled_drift(guarded_database):
    """A database migrated to head matches the models exactly (`alembic check`)."""
    database_url = guarded_database.migration_database_url
    engine = create_engine(database_url)
    try:
        with engine.connect() as connection:
            assert_workspace_schema_ready(connection)
        command.check(_config(database_url))
    finally:
        engine.dispose()


# Every table structural_rows.sql populates, keyed by the column that identifies a row.
STRUCTURAL_ROW_KEYS = {
    "units": "symbol",
    "roles": "name",
    "workspaces": "slug",
    "system_settings": "key",
    "audit_chain_head": "id",
}


def _structural_rows(connection) -> dict[str, set]:
    return {
        table: set(connection.execute(text(f"SELECT {column} FROM {table}")).scalars())
        for table, column in STRUCTURAL_ROW_KEYS.items()
    }


def _alembic(target, *arguments: str) -> subprocess.CompletedProcess[str]:
    """Run Alembic against one sibling database.

    A subprocess rather than `alembic.command`: `alembic/env.py` takes its URL from
    `MIGRATION_DATABASE_URL` / `DATABASE_URL` ahead of the config, and the test
    process carries those for the primary test database.
    """
    return subprocess.run(
        [sys.executable, "-m", "alembic", *arguments],
        cwd=BACKEND_ROOT,
        env=target.child_environment(),
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.integration
def test_frozen_baseline_upgrades_to_head_without_losing_its_rows(guarded_database):
    """The deployed baseline must reach head through the appended revisions alone.

    Builds a database at the frozen baseline, records the structural rows, upgrades to
    head, and requires the rows to survive and the result to match the models. Every
    appended revision is exercised on every run, from the schema that is actually in
    the field rather than from a fresh `create_all`.
    """
    target = guarded_database.for_sibling_database(f"{guarded_database.target.database}_forward")
    reset_test_database(target)
    engine = create_engine(target.migration_database_url)
    try:
        baseline = _alembic(target, "upgrade", FROZEN_BASELINE_REVISION)
        assert baseline.returncode == 0, baseline.stderr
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
            negative_error.value.orig.diag.constraint_name
            == "chk_runs_data_revision_nonnegative"
        )
    finally:
        engine.dispose()


@pytest.mark.integration
def test_unknown_revision_is_refused_with_the_history_rule(guarded_database):
    """A database stamped with a revision this checkout does not know must not migrate."""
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


# Tables the infinity constraints cover.
INFINITY_CONSTRAINED_TABLES = ("measurements", "measurements_normalized", "measurements_raw")


def _insert_probe_measurement(connection, workspace_id, type_id, *, time_hours, value):
    """Insert one curated measurement, with time and value as float8 literals.

    Literals rather than bound parameters: the point of the probe is the exact text
    PostgreSQL parses, including the spellings a driver would not send.
    """
    return connection.execute(
        text(
            f"""
            INSERT INTO measurements
                (workspace_id, measurement_type_id, time_hours, value_numeric)
            VALUES
                (:workspace_id, :type_id, '{time_hours}'::float8, '{value}'::float8)
            RETURNING id
            """
        ),
        {"workspace_id": workspace_id, "type_id": type_id},
    ).scalar_one()


@pytest.mark.integration
def test_infinite_measurements_are_deleted_then_forbidden(guarded_database):
    """The revision must clear legacy infinities and block new ones (#649).

    An infinity cannot be serialized to JSON, so one stored row made the run's data
    endpoint fail on every request. The revision has to repair databases that already
    hold such a row, not merely stop the next one.

    NaN is checked here too, in the opposite direction: it stays storable, because
    ``docs/contracts/fixtures/run-data-bounded-selection.json`` locks it as a stored
    "no reading" marker the selectors drop before counting.
    """
    target = guarded_database.for_sibling_database(f"{guarded_database.target.database}_finite")
    reset_test_database(target)
    engine = create_engine(target.migration_database_url)
    try:
        baseline = _alembic(target, "upgrade", FROZEN_BASELINE_REVISION)
        assert baseline.returncode == 0, baseline.stderr

        with engine.begin() as connection:
            workspace_id = connection.execute(
                text("SELECT id FROM workspaces ORDER BY slug LIMIT 1")
            ).scalar_one()
            type_id = connection.execute(
                text(
                    """
                    INSERT INTO measurement_types (code, name)
                    VALUES ('infinity_probe', 'Infinity probe')
                    RETURNING id
                    """
                )
            ).scalar_one()
            probes = {
                name: _insert_probe_measurement(
                    connection,
                    workspace_id,
                    type_id,
                    time_hours=time_hours,
                    value=value,
                )
                for name, time_hours, value in (
                    ("good", "1.5", "42.0"),
                    ("nan_value", "4.0", "NaN"),
                    ("infinite_value", "2.0", "Infinity"),
                    ("negative_infinite_value", "3.0", "-Infinity"),
                    ("infinite_time", "Infinity", "7.0"),
                )
            }

        head = _alembic(target, "upgrade", "head")
        assert head.returncode == 0, head.stderr
        assert "Deleted 3 infinite row(s) from measurements" in head.stderr

        with engine.connect() as connection:
            surviving = set(
                connection.execute(
                    text("SELECT id FROM measurements WHERE measurement_type_id = :type_id"),
                    {"type_id": type_id},
                ).scalars()
            )
            constrained = set(
                connection.execute(
                    text(
                        """
                        SELECT conrelid::regclass::text
                        FROM pg_constraint
                        WHERE contype = 'c' AND conname LIKE 'chk\\_%\\_not\\_infinite'
                        """
                    )
                ).scalars()
            )
        assert surviving == {probes["good"], probes["nan_value"]}
        assert constrained == set(INFINITY_CONSTRAINED_TABLES)

        for label, time_hours, value, constraint in (
            ("value", "5.0", "Infinity", "chk_measurements_value_numeric_not_infinite"),
            ("negative value", "5.0", "-Infinity", "chk_measurements_value_numeric_not_infinite"),
            ("time", "Infinity", "5.0", "chk_measurements_time_hours_not_infinite"),
        ):
            with pytest.raises(IntegrityError) as rejected:
                with engine.begin() as connection:
                    _insert_probe_measurement(
                        connection,
                        workspace_id,
                        type_id,
                        time_hours=time_hours,
                        value=value,
                    )
            assert rejected.value.orig.sqlstate == "23514", label
            assert rejected.value.orig.diag.constraint_name == constraint, label

        # The comparisons reject both infinities without catching NaN, which the
        # run-data selection contract still expects to find stored.
        with engine.begin() as connection:
            _insert_probe_measurement(
                connection, workspace_id, type_id, time_hours="6.0", value="NaN"
            )
    finally:
        engine.dispose()


def _insert_source(connection, workspace_id, run_id, *, name, file_kind):
    """Insert one data source, optionally linked to an upload declaring a file kind.

    ``file_kind`` of None stands for the two shapes that predate assay uploads: a
    source with no uploaded file at all, and one whose upload metadata never
    carried the key.
    """
    uploaded_file_id = None
    if file_kind is not None:
        uploaded_file_id = connection.execute(
            text(
                """
                INSERT INTO uploaded_files
                    (workspace_id, filename, file_size, status, upload_metadata)
                VALUES (:workspace_id, :name, 10, 'completed', CAST(:metadata AS jsonb))
                RETURNING id
                """
            ),
            {
                "workspace_id": workspace_id,
                "name": f"{name}.csv",
                "metadata": json.dumps({"file_kind": file_kind, "timezone": "UTC"}),
            },
        ).scalar_one()
    return connection.execute(
        text(
            """
            INSERT INTO data_sources
                (workspace_id, run_id, uploaded_file_id, source_type, source_name)
            VALUES (:workspace_id, :run_id, :uploaded_file_id, 'csv_upload', :name)
            RETURNING id
            """
        ),
        {
            "workspace_id": workspace_id,
            "run_id": run_id,
            "uploaded_file_id": uploaded_file_id,
            "name": name,
        },
    ).scalar_one()


@pytest.mark.integration
def test_source_kind_is_backfilled_from_the_upload_and_then_constrained(guarded_database):
    """Existing sources must keep the kind they were ingested as (#644).

    ``file_kind`` lived only in the upload request and its metadata, so reprocess
    ran the time-series pipeline over assay files and superseded their results.
    The revision has to recover the kind of the sources already in the field, not
    merely record it for the next upload: an unbackfilled assay source reads as a
    time-series source and stays reprocessable.
    """
    target = guarded_database.for_sibling_database(f"{guarded_database.target.database}_kind")
    reset_test_database(target)
    engine = create_engine(target.migration_database_url)
    try:
        baseline = _alembic(target, "upgrade", FROZEN_BASELINE_REVISION)
        assert baseline.returncode == 0, baseline.stderr

        with engine.begin() as connection:
            workspace_id = connection.execute(
                text("SELECT id FROM workspaces ORDER BY slug LIMIT 1")
            ).scalar_one()
            run_id = connection.execute(
                text(
                    """
                    INSERT INTO runs (workspace_id, name)
                    VALUES (:workspace_id, 'Source kind run')
                    RETURNING id
                    """
                ),
                {"workspace_id": workspace_id},
            ).scalar_one()
            sources = {
                name: _insert_source(
                    connection,
                    workspace_id,
                    run_id,
                    name=name,
                    file_kind=file_kind,
                )
                for name, file_kind in (
                    ("assay-source", "assay"),
                    ("timeseries-source", "timeseries"),
                    ("unlinked-source", None),
                )
            }

        head = _alembic(target, "upgrade", "head")
        assert head.returncode == 0, head.stderr
        assert "Marked 1 data source(s) as assay sources" in head.stderr

        with engine.connect() as connection:
            kinds = dict(
                connection.execute(
                    text(
                        "SELECT id, source_kind FROM data_sources WHERE id = ANY(:ids)"
                    ),
                    {"ids": list(sources.values())},
                ).all()
            )
        assert kinds[sources["assay-source"]] == "assay"
        assert kinds[sources["timeseries-source"]] == "timeseries"
        assert kinds[sources["unlinked-source"]] == "timeseries"

        # A new source with no stated kind is a time-series source, matching the
        # upload endpoint's own default for the form field.
        with engine.begin() as connection:
            defaulted = _insert_source(
                connection, workspace_id, run_id, name="defaulted-source", file_kind=None
            )
            assert connection.execute(
                text("SELECT source_kind FROM data_sources WHERE id = :id"),
                {"id": defaulted},
            ).scalar_one() == "timeseries"

        with pytest.raises(IntegrityError) as rejected:
            with engine.begin() as connection:
                connection.execute(
                    text(
                        """
                        UPDATE data_sources SET source_kind = 'proteomics'
                        WHERE id = :id
                        """
                    ),
                    {"id": sources["assay-source"]},
                )
        assert rejected.value.orig.sqlstate == "23514"
        assert rejected.value.orig.diag.constraint_name == "chk_data_sources_source_kind"

        with pytest.raises(IntegrityError) as null_kind:
            with engine.begin() as connection:
                connection.execute(
                    text("UPDATE data_sources SET source_kind = NULL WHERE id = :id"),
                    {"id": sources["assay-source"]},
                )
        assert null_kind.value.orig.sqlstate == "23502"
    finally:
        engine.dispose()


@pytest.mark.integration
def test_source_interpretation_backfill_identity_and_immutability(guarded_database):
    """Legacy and strict interpretations of identical bytes remain distinct (#645)."""
    target = guarded_database.for_sibling_database(
        f"{guarded_database.target.database}_interpretation"
    )
    reset_test_database(target)
    engine = create_engine(target.migration_database_url)
    try:
        before = _alembic(target, "upgrade", "source_kind_20260830_01")
        assert before.returncode == 0, before.stderr

        with engine.begin() as connection:
            workspace_id = connection.execute(
                text("SELECT id FROM workspaces ORDER BY slug LIMIT 1")
            ).scalar_one()
            run_id = connection.execute(
                text(
                    """
                    INSERT INTO runs (workspace_id, name)
                    VALUES (:workspace_id, 'Interpretation identity run')
                    RETURNING id
                    """
                ),
                {"workspace_id": workspace_id},
            ).scalar_one()
            upload_id = connection.execute(
                text(
                    """
                    INSERT INTO uploaded_files
                        (workspace_id, filename, file_size, status, upload_metadata)
                    VALUES
                        (:workspace_id, 'legacy.csv', 10, 'completed',
                         '{"file_kind":"timeseries","timezone":"America/Los_Angeles"}')
                    RETURNING id
                    """
                ),
                {"workspace_id": workspace_id},
            ).scalar_one()
            legacy_id = connection.execute(
                text(
                    """
                    INSERT INTO data_sources
                        (workspace_id, run_id, uploaded_file_id, source_type,
                         source_kind, source_name, checksum)
                    VALUES
                        (:workspace_id, :run_id, :upload_id, 'csv_upload',
                         'timeseries', 'legacy', :checksum)
                    RETURNING id
                    """
                ),
                {
                    "workspace_id": workspace_id,
                    "run_id": run_id,
                    "upload_id": upload_id,
                    "checksum": "a" * 64,
                },
            ).scalar_one()

        head = _alembic(target, "upgrade", "head")
        assert head.returncode == 0, head.stderr

        with engine.begin() as connection:
            legacy = connection.execute(
                text(
                    """
                    SELECT source_kind, interpretation_timezone, timestamp_policy,
                           parser_version, interpretation_fingerprint
                    FROM data_sources WHERE id = :id
                    """
                ),
                {"id": legacy_id},
            ).one()
            legacy_profile = SourceInterpretation(
                kind="timeseries",
                timezone="America/Los_Angeles",
                timestamp_policy="legacy_pandas_infer_utc_v1",
                parser_version="fermplot_csv_legacy_v1",
            )
            assert tuple(legacy[:4]) == (
                "timeseries",
                "America/Los_Angeles",
                "legacy_pandas_infer_utc_v1",
                "fermplot_csv_legacy_v1",
            )
            assert legacy.interpretation_fingerprint == legacy_profile.fingerprint

            variants = (
                SourceInterpretation(kind="timeseries", timezone="UTC"),
                SourceInterpretation(kind="assay", timezone="UTC"),
                SourceInterpretation(kind="timeseries", timezone="America/Los_Angeles"),
                SourceInterpretation(
                    kind="timeseries",
                    timezone="UTC",
                    parser_version="fermplot_csv_v3",
                ),
            )
            inserted: list[tuple[object, SourceInterpretation]] = []
            for index, profile in enumerate(variants):
                source_id, fingerprint = connection.execute(
                    text(
                        """
                        INSERT INTO data_sources
                            (workspace_id, run_id, source_type, source_kind,
                             interpretation_timezone, timestamp_policy, parser_version,
                             source_name, checksum)
                        VALUES
                            (:workspace_id, :run_id, 'csv_upload', :kind,
                             :timezone, :policy, :parser, :name, :checksum)
                        RETURNING id, interpretation_fingerprint
                        """
                    ),
                    {
                        "workspace_id": workspace_id,
                        "run_id": run_id,
                        "kind": profile.kind,
                        "timezone": profile.timezone,
                        "policy": profile.timestamp_policy,
                        "parser": profile.parser_version,
                        "name": f"variant-{index}",
                        "checksum": "a" * 64,
                    },
                ).one()
                assert fingerprint == profile.fingerprint
                inserted.append((source_id, profile))

        with pytest.raises(IntegrityError) as duplicate:
            with engine.begin() as connection:
                profile = variants[0]
                connection.execute(
                    text(
                        """
                        INSERT INTO data_sources
                            (workspace_id, run_id, source_type, source_kind,
                             interpretation_timezone, timestamp_policy, parser_version,
                             source_name, checksum)
                        VALUES
                            (:workspace_id, :run_id, 'csv_upload', :kind,
                             :timezone, :policy, :parser, 'duplicate', :checksum)
                        """
                    ),
                    {
                        "workspace_id": workspace_id,
                        "run_id": run_id,
                        "kind": profile.kind,
                        "timezone": profile.timezone,
                        "policy": profile.timestamp_policy,
                        "parser": profile.parser_version,
                        "checksum": "a" * 64,
                    },
                )
        assert (
            duplicate.value.orig.diag.constraint_name
            == "ix_data_sources_run_checksum_interpretation"
        )

        with pytest.raises(IntegrityError) as immutable:
            with engine.begin() as connection:
                connection.execute(
                    text(
                        """
                        UPDATE data_sources SET interpretation_timezone = 'Europe/London'
                        WHERE id = :id
                        """
                    ),
                    {"id": inserted[0][0]},
                )
        assert immutable.value.orig.diag.constraint_name == "data_source_interpretation_immutable"
    finally:
        engine.dispose()
