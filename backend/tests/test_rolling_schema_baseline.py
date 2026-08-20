"""Permanent invariants for the mutable rolling pre-user schema baseline."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

from app.db.test_database import reset_test_database
from app.db.workspace_readiness import REQUIRED_REVISION, assert_workspace_schema_ready
from app.models.domain import Unit

BACKEND_ROOT = Path(__file__).resolve().parents[1]
VERSIONS = BACKEND_ROOT / "alembic" / "versions"
STRUCTURAL_SEED = BACKEND_ROOT / "app" / "db" / "current_schema" / "structural_seed.sql"
_UNIT_INSERT = re.compile(
    r"INSERT INTO public\.units \([^)]*\) VALUES \('[^']*', '([^']*)'"
)


def _seeded_unit_symbols() -> list[str]:
    """Read the unit symbols the structural seed inserts."""
    return _UNIT_INSERT.findall(STRUCTURAL_SEED.read_text())


def _config(database_url: str) -> Config:
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", database_url)
    return config


def test_repository_has_one_rolling_schema_revision():
    revisions = sorted(VERSIONS.glob("[0-9]*.py"))
    assert [revision.name for revision in revisions] == ["0001_pre_user_baseline.py"]
    assert REQUIRED_REVISION == "pre_user_20260820_01"


def test_seeded_unit_symbols_fit_the_modelled_column():
    """Every seeded unit symbol must fit the width the Unit model declares.

    The structural seed writes `units` rows as literal SQL, so a symbol longer
    than the modelled column only fails when a database is actually built.
    """
    limit = Unit.__table__.c.symbol.type.length
    symbols = _seeded_unit_symbols()

    assert symbols, f"no unit INSERTs found in {STRUCTURAL_SEED}"
    oversized = [symbol for symbol in symbols if len(symbol) > limit]
    assert not oversized, (
        f"unit symbols exceed Unit.symbol's {limit}-character column: {oversized}"
    )


@pytest.mark.integration
def test_fresh_baseline_is_ready_and_has_no_modeled_drift(guarded_database):
    database_url = guarded_database.migration_database_url
    engine = create_engine(database_url)
    try:
        with engine.connect() as connection:
            assert_workspace_schema_ready(connection)
        command.check(_config(database_url))
    finally:
        engine.dispose()


@pytest.mark.integration
def test_stale_pre_user_revision_points_to_rebuild(guarded_database):
    stale = guarded_database.for_sibling_database(
        f"{guarded_database.target.database}_stale"
    )
    reset_test_database(stale)
    engine = create_engine(stale.migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "CREATE TABLE alembic_version "
                    "(version_num VARCHAR(32) NOT NULL PRIMARY KEY)"
                )
            )
            connection.execute(
                text("INSERT INTO alembic_version VALUES ('0014_cell_culture_units')")
            )
        completed = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=BACKEND_ROOT,
            env=stale.child_environment(),
            capture_output=True,
            text=True,
            check=False,
        )
        assert completed.returncode != 0
        assert "stale pre-user schema revision" in completed.stderr
        assert "make dev-db-rebuild" in completed.stderr
    finally:
        engine.dispose()


def test_schema_fingerprint_is_pinned_to_the_current_revision():
    """A schema change without a revision bump must fail before it reaches a database.

    Rebuild the pin with ``python -m app.db.current_schema.fingerprint --write``
    only after bumping the baseline revision ID.
    """
    from app.db.current_schema import fingerprint

    pinned_revision, pinned_fingerprint = fingerprint.read_pin()
    current_revision = fingerprint.current_head_revision()
    current_fingerprint = fingerprint.compute_schema_fingerprint()

    assert pinned_revision == REQUIRED_REVISION == current_revision, (
        "The FINGERPRINT pin names a different revision than the Alembic head; "
        "run `python -m app.db.current_schema.fingerprint --write` after bumping."
    )
    assert pinned_fingerprint == current_fingerprint, (
        "The models or current_schema SQL changed without a baseline revision bump. "
        "Bump the revision ID in backend/alembic/versions/0001_pre_user_baseline.py, "
        "then run `python -m app.db.current_schema.fingerprint --write` and "
        "`make dev-db-rebuild`."
    )
