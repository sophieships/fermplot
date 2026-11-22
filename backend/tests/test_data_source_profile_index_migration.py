"""Revision source_profile_idx_20261122_01 indexes the data sources of a profile revision."""

import pytest
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text

from tests.migration_fixtures import _alembic, alembic_config, prepared_target

pytestmark = pytest.mark.integration

_INDEX = "idx_data_sources_source_profile_revision_id"


def _revisions(target) -> tuple[str, str]:
    """Return the index revision and its parent, found by file name."""
    scripts = ScriptDirectory.from_config(alembic_config(target.migration_database_url))
    (script,) = [
        script
        for script in scripts.walk_revisions()
        if script.path.endswith("_data_source_profile_index.py")
    ]
    return script.revision, script.down_revision


def _state(engine) -> tuple[list[list[str]], str]:
    with engine.connect() as connection:
        columns = [
            index["column_names"]
            for index in inspect(connection).get_indexes("data_sources")
            if index["name"] == _INDEX
        ]
        return columns, connection.execute(
            text("SELECT version_num FROM alembic_version")
        ).scalar_one()


def test_upgrade_indexes_the_profile_revision_and_downgrade_drops_it(guarded_database):
    revision, previous = _revisions(guarded_database)
    target = prepared_target(guarded_database, "source_profile_index", previous)
    engine = create_engine(target.migration_database_url)
    try:
        assert _state(engine) == ([], previous)

        upgrade = _alembic(target, "upgrade", revision)
        assert upgrade.returncode == 0, upgrade.stderr
        assert _state(engine) == ([["source_profile_revision_id"]], revision)

        downgrade = _alembic(target, "downgrade", previous)
        assert downgrade.returncode == 0, downgrade.stderr
        assert _state(engine) == ([], previous)
    finally:
        engine.dispose()
