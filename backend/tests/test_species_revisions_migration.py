"""Revision species_revisions_20261127_01 adds species revisions and the species audit
target, and its downgrade removes both."""

import pytest
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session

from tests.migration_fixtures import _alembic, alembic_config, prepared_target

pytestmark = pytest.mark.integration


def _revisions(target) -> tuple[str, str]:
    scripts = ScriptDirectory.from_config(alembic_config(target.migration_database_url))
    (script,) = [
        script
        for script in scripts.walk_revisions()
        if script.path.endswith("_species_revisions.py")
    ]
    return script.revision, script.down_revision


def test_upgrade_admits_species_revisions_and_audit_rows_and_downgrade_removes_them(
    guarded_database,
):
    revision, previous = _revisions(guarded_database)
    target = prepared_target(guarded_database, "species_revisions", previous)
    engine = create_engine(target.migration_database_url)
    try:
        upgrade = _alembic(target, "upgrade", revision)
        assert upgrade.returncode == 0, upgrade.stderr

        with Session(engine) as db:
            db.execute(
                text(
                    "INSERT INTO species_revisions (species_code, version, changed_by, snapshot) "
                    "VALUES ('glucose', 1, 'probe', '{}'::jsonb)"
                )
            )
            db.execute(
                text(
                    "INSERT INTO audit_logs (actor, action, target_type, target_id) "
                    "VALUES ('probe', 'update', 'species', 'glucose')"
                )
            )
            db.commit()

        downgrade = _alembic(target, "downgrade", previous)
        assert downgrade.returncode == 0, downgrade.stderr

        with Session(engine) as db:
            assert (
                db.execute(
                    text("SELECT count(*) FROM audit_logs WHERE target_type = 'species'")
                ).scalar_one()
                == 0
            )
        tables = inspect(engine).get_table_names()
        assert "species_revisions" not in tables
        assert "species" in tables
    finally:
        engine.dispose()
