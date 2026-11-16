"""Revision staged_fingerprints_20261116_01 stores a staged file's layout fingerprint."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, _refused, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "point_overrides_20261116_01"
FINGERPRINTS_REVISION = "staged_fingerprints_20261116_01"

_STAGE = (
    "INSERT INTO staged_source_files "
    "(id, workspace_id, original_name, file_path, size_bytes, sha256, media_type, staged_by, "
    "expires_at) SELECT :id, id, 'run.csv', 'staged/run.csv', 10, repeat('a', 64), "
    "'text/csv', 'tester', now() + interval '1 day' FROM workspaces ORDER BY slug LIMIT 1"
)
_FINGERPRINT = "UPDATE staged_source_files SET layout_fingerprint = :fingerprint WHERE id = :id"


def _fingerprint(engine, staged) -> str | None:
    with engine.connect() as connection:
        return connection.execute(
            text("SELECT layout_fingerprint FROM staged_source_files WHERE id = :id"),
            {"id": staged},
        ).scalar_one()


def test_a_staged_file_from_before_has_no_fingerprint_and_a_fingerprint_is_checked(
    guarded_database,
):
    target = prepared_target(guarded_database, "staged_fingerprints", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        staged = uuid4()
        with engine.begin() as connection:
            connection.execute(text(_STAGE), {"id": staged})

        upgrade = _alembic(target, "upgrade", FINGERPRINTS_REVISION)
        assert upgrade.returncode == 0, upgrade.stderr
        assert _fingerprint(engine, staged) is None

        fingerprint = "layout-v1:" + "c" * 64
        with engine.begin() as connection:
            connection.execute(text(_FINGERPRINT), {"id": staged, "fingerprint": fingerprint})
        assert _fingerprint(engine, staged) == fingerprint
        refused = _refused(engine, _FINGERPRINT, {"id": staged, "fingerprint": "c" * 64})
        assert refused == ("23514", "chk_staged_source_files_layout_fingerprint")

        downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgrade.returncode == 0, downgrade.stderr
        again = _alembic(target, "upgrade", FINGERPRINTS_REVISION)
        assert again.returncode == 0, again.stderr
        assert _fingerprint(engine, staged) is None
    finally:
        engine.dispose()
