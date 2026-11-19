"""Revision staged_layouts_20261119_01 records each table a staged file holds."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, _refused, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "replay_outcomes_20261119_01"
LAYOUTS_REVISION = "staged_layouts_20261119_01"
FINGERPRINT = "layout-v1:" + "c" * 64

_STAGE = (
    "INSERT INTO staged_source_files "
    "(id, workspace_id, original_name, file_path, size_bytes, sha256, media_type, staged_by, "
    "expires_at, layout_fingerprint) VALUES (:id, :workspace, 'plate.xlsx', 'staged/plate.xlsx', "
    "10, repeat('a', 64), 'application/zip', 'tester', now() + interval '1 day', :fingerprint)"
)
_TABLE = (
    "INSERT INTO staged_source_file_layouts "
    "(staged_source_file_id, workspace_id, sheet, layout_fingerprint) "
    "SELECT id, COALESCE(:workspace, workspace_id), :sheet, :fingerprint "
    "FROM staged_source_files WHERE id = :id"
)
_HELD = "SELECT count(*) FROM staged_source_file_layouts WHERE staged_source_file_id = :id"
_PRESENT = text(
    "SELECT to_regclass('public.staged_source_file_layouts') IS NOT NULL,"
    " to_regclass('public.idx_staged_source_files_workspace_fingerprint') IS NOT NULL"
)


def _held(engine, staged) -> int:
    with engine.connect() as connection:
        return connection.execute(text(_HELD), {"id": staged}).scalar_one()


def test_a_staged_file_from_before_holds_no_table_and_a_held_table_is_checked(guarded_database):
    target = prepared_target(guarded_database, "staged_layouts", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        before, after = uuid4(), uuid4()
        with engine.begin() as connection:
            home = connection.execute(
                text("SELECT id FROM workspaces ORDER BY slug LIMIT 1")
            ).scalar_one()
            staged = {"id": before, "workspace": home, "fingerprint": FINGERPRINT}
            connection.execute(text(_STAGE), staged)
            other = connection.execute(
                text(
                    "INSERT INTO workspaces (slug, name) VALUES ('elsewhere', 'Elsewhere') RETURNING id"
                )
            ).scalar_one()

        upgrade = _alembic(target, "upgrade", LAYOUTS_REVISION)
        assert upgrade.returncode == 0, upgrade.stderr
        assert _held(engine, before) == 0

        table = {"id": after, "workspace": None, "sheet": "Data", "fingerprint": FINGERPRINT}
        delimited = {**table, "sheet": None}
        with engine.begin() as connection:
            connection.execute(text(_STAGE), {**staged, "id": after, "fingerprint": None})
            for row in (table, {**table, "sheet": "Reference"}, delimited):
                connection.execute(text(_TABLE), row)
        assert _held(engine, after) == 3
        for repeated in (table, delimited):
            assert _refused(engine, _TABLE, repeated) == (
                "23505",
                "uq_staged_source_file_layouts_table",
            )
        assert _refused(engine, _TABLE, {**table, "fingerprint": "c" * 64}) == (
            "23514",
            "chk_staged_source_file_layouts_fingerprint",
        )
        assert _refused(engine, _TABLE, {**table, "sheet": "Other", "workspace": other}) == (
            "23503",
            "fk_staged_source_file_layouts_file_owner",
        )
        with engine.begin() as connection:
            connection.execute(
                text("DELETE FROM staged_source_files WHERE id = :id"), {"id": after}
            )
        assert _held(engine, after) == 0

        downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgrade.returncode == 0, downgrade.stderr
        with engine.connect() as connection:
            assert connection.execute(_PRESENT).one() == (False, True)
        again = _alembic(target, "upgrade", LAYOUTS_REVISION)
        assert again.returncode == 0, again.stderr
        with engine.connect() as connection:
            assert connection.execute(_PRESENT).one() == (True, False)
        assert _held(engine, before) == 0
        head = _alembic(target, "upgrade", "head")
        assert head.returncode == 0, head.stderr
        checked = _alembic(target, "check")
        assert checked.returncode == 0, checked.stdout + checked.stderr
    finally:
        engine.dispose()
