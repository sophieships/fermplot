"""Revision source_file_batches_20261116_01 records batches and lets their receipt carry intents."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, _refused, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "drop_legacy_analysis_20261116_01"
BATCHES_REVISION = "source_file_batches_20261116_01"

_PROFILE = (
    "INSERT INTO source_profiles (id, workspace_id, name, created_by) "
    "SELECT :profile, id, 'Reader', 'tester' FROM workspaces ORDER BY slug LIMIT 1"
)
_REVISION = (
    "INSERT INTO source_profile_revisions "
    "(id, workspace_id, profile_id, revision_number, body, proposed_by, example_sha256) "
    "SELECT :revision, workspace_id, id, 1, '{\"layout\": {}}', 'tester', repeat('a', 64) "
    "FROM source_profiles WHERE id = :profile"
)
_BATCH_FILE = (
    "INSERT INTO source_file_batch_files "
    "(workspace_id, receipt_id, position, source_file_id, filename, "
    "source_profile_revision_id, place, new_run_name) "
    "SELECT workspace_id, :receipt, 0, :staged, 'run.csv', id, :place, :name "
    "FROM source_profile_revisions WHERE id = :revision"
)


def _table(engine) -> bool:
    with engine.connect() as connection:
        found = connection.execute(text("SELECT to_regclass('public.source_file_batch_files')"))
        return found.scalar_one() is not None


def test_a_batch_file_needs_one_place_and_its_batch_receipt(guarded_database):
    target = prepared_target(guarded_database, "source_file_batches", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        assert not _table(engine)
        upgrade = _alembic(target, "upgrade", BATCHES_REVISION)
        assert upgrade.returncode == 0, upgrade.stderr
        assert _table(engine)

        profile, revision = uuid4(), uuid4()
        with engine.begin() as connection:
            connection.execute(text(_PROFILE), {"profile": profile})
            connection.execute(text(_REVISION), {"revision": revision, "profile": profile})
        row = {"receipt": uuid4(), "staged": uuid4(), "revision": revision, "place": "new_run"}
        unplaced = _refused(engine, _BATCH_FILE, {**row, "place": None, "name": None})
        assert unplaced == ("23514", "chk_source_file_batch_files_outcome")
        unnamed = _refused(engine, _BATCH_FILE, {**row, "name": None})
        assert unnamed == ("23514", "chk_source_file_batch_files_place")
        untrimmed = _refused(engine, _BATCH_FILE, {**row, "name": " R1"})
        assert untrimmed == ("23514", "chk_source_file_batch_files_place")
        unreceipted = _refused(engine, _BATCH_FILE, {**row, "name": "R1"})
        assert unreceipted[0] in {"23503", "23514"}

        downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgrade.returncode == 0, downgrade.stderr
        assert not _table(engine)
        again = _alembic(target, "upgrade", BATCHES_REVISION)
        assert again.returncode == 0, again.stderr
    finally:
        engine.dispose()
