"""Permanent invariants of the frozen schema baseline and the append-only history after it."""

from __future__ import annotations

import hashlib
import re
import subprocess
import sys
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text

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
    "schema.sql": "fd511535de849e51d03ab7766840d491fd73fa9651ecfe84abca6934a0d6bd26",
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
    """Every revision descends from the frozen root, and there is exactly one head."""
    script = _script_directory()
    revisions = list(script.walk_revisions())
    roots = [rev for rev in revisions if rev.down_revision is None]

    assert [rev.revision for rev in roots] == [FROZEN_BASELINE_REVISION]
    assert list(script.get_heads()) == [REQUIRED_REVISION], (
        "Alembic has more than one head; merge the branches into one linear history."
    )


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
        with engine.connect() as connection:
            baseline_units = set(connection.execute(text("SELECT symbol FROM units")).scalars())
            baseline_roles = set(connection.execute(text("SELECT name FROM roles")).scalars())
        assert baseline_units and baseline_roles

        head = _alembic(target, "upgrade", "head")
        assert head.returncode == 0, head.stderr
        check = _alembic(target, "check")
        assert check.returncode == 0, check.stdout + check.stderr
        with engine.connect() as connection:
            assert_workspace_schema_ready(connection)
            assert baseline_units <= set(
                connection.execute(text("SELECT symbol FROM units")).scalars()
            )
            assert baseline_roles <= set(
                connection.execute(text("SELECT name FROM roles")).scalars()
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
