"""Revision source_profiles_20261115_01 adds source profiles without touching existing sources."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, _refused, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "assay_acquisition_20261115_01"
PROFILES_REVISION = "source_profiles_20261115_01"

_RUN = (
    "INSERT INTO runs (id, workspace_id, name, status) "
    "SELECT :run, id, 'profiled', 'completed' FROM workspaces ORDER BY slug LIMIT 1"
)
_SOURCE = (
    "INSERT INTO data_sources (id, workspace_id, run_id, source_type, source_kind) "
    "SELECT :source, workspace_id, id, 'csv_upload', 'timeseries' FROM runs WHERE id = :run"
)
_PROFILE = (
    "INSERT INTO source_profiles (id, workspace_id, name, created_by) "
    "SELECT :profile, workspace_id, 'Reader', 'tester' FROM runs WHERE id = :run"
)
_REVISION = (
    "INSERT INTO source_profile_revisions "
    "(id, workspace_id, profile_id, revision_number, body, proposed_by, example_sha256) "
    "SELECT :revision, workspace_id, id, 1, '{\"layout\": {}}', 'tester', repeat('a', 64) "
    "FROM source_profiles WHERE id = :profile"
)
_AUDIT = (
    "INSERT INTO audit_logs (actor, action, target_type, target_id) "
    "VALUES ('tester', 'create', 'source_profile', :profile)"
)


def test_sources_survive_the_upgrade_and_freeze_the_revision_they_were_read_under(
    guarded_database,
):
    target = prepared_target(guarded_database, "source_profiles", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        run, source, profile, revision = uuid4(), uuid4(), uuid4(), uuid4()
        with engine.begin() as connection:
            connection.execute(text(_RUN), {"run": run})
            connection.execute(text(_SOURCE), {"source": source, "run": run})

        upgrade = _alembic(target, "upgrade", PROFILES_REVISION)
        assert upgrade.returncode == 0, upgrade.stderr
        with engine.begin() as connection:
            assert (
                connection.execute(
                    text("SELECT source_profile_revision_id FROM data_sources WHERE id = :id"),
                    {"id": source},
                ).scalar_one()
                is None
            )
            connection.execute(text(_PROFILE), {"profile": profile, "run": run})
            connection.execute(text(_REVISION), {"revision": revision, "profile": profile})
            connection.execute(text(_AUDIT), {"profile": str(profile)})
        assert _refused(
            engine,
            "UPDATE data_sources SET source_profile_revision_id = :revision WHERE id = :id",
            {"revision": revision, "id": source},
        ) == ("23514", "data_source_interpretation_immutable")

        downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgrade.returncode == 0, downgrade.stderr
        with engine.connect() as connection:
            assert (
                connection.execute(
                    text("SELECT count(*) FROM audit_logs WHERE target_id = :profile"),
                    {"profile": str(profile)},
                ).scalar_one()
                == 0
            )
            assert (
                connection.execute(
                    text("SELECT count(*) FROM data_sources WHERE id = :id"), {"id": source}
                ).scalar_one()
                == 1
            )
        again = _alembic(target, "upgrade", PROFILES_REVISION)
        assert again.returncode == 0, again.stderr
        with engine.connect() as connection:
            assert (
                connection.execute(text("SELECT count(*) FROM source_profiles")).scalar_one() == 0
            )
    finally:
        engine.dispose()
