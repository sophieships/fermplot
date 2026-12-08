"""Database enforcement of staged file and table layout identity."""

from uuid import uuid4

import pytest
from sqlalchemy import text

from tests.migration_fixtures import _refused
from tests.migration_fixtures import migrated_engine as migrated_engine

pytestmark = pytest.mark.integration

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


def _held(engine, staged) -> int:
    with engine.connect() as connection:
        return connection.execute(text(_HELD), {"id": staged}).scalar_one()


def test_staged_tables_are_unique_well_formed_and_owned_by_their_file(migrated_engine):
    engine = migrated_engine
    staged_id = uuid4()
    with engine.begin() as connection:
        home = connection.execute(
            text("SELECT id FROM workspaces ORDER BY slug LIMIT 1")
        ).scalar_one()
        other = connection.execute(
            text(
                "INSERT INTO workspaces (slug, name) VALUES ('elsewhere', 'Elsewhere') RETURNING id"
            )
        ).scalar_one()

    table = {"id": staged_id, "workspace": None, "sheet": "Data", "fingerprint": FINGERPRINT}
    delimited = {**table, "sheet": None}
    with engine.begin() as connection:
        connection.execute(text(_STAGE), {"id": staged_id, "workspace": home, "fingerprint": None})
        for row in (table, {**table, "sheet": "Reference"}, delimited):
            connection.execute(text(_TABLE), row)
    assert _held(engine, staged_id) == 3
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
            text("DELETE FROM staged_source_files WHERE id = :id"), {"id": staged_id}
        )
    assert _held(engine, staged_id) == 0


def test_a_staged_file_fingerprint_is_optional_and_requires_its_version_prefix(migrated_engine):
    staged_id = uuid4()
    change = "UPDATE staged_source_files SET layout_fingerprint = :fingerprint WHERE id = :id"
    with migrated_engine.begin() as connection:
        workspace = connection.scalar(text("SELECT id FROM workspaces ORDER BY slug LIMIT 1"))
        connection.execute(
            text(_STAGE), {"id": staged_id, "workspace": workspace, "fingerprint": None}
        )
        query = text("SELECT layout_fingerprint FROM staged_source_files WHERE id = :id")
        assert connection.scalar(query, {"id": staged_id}) is None
        connection.execute(text(change), {"id": staged_id, "fingerprint": FINGERPRINT})
        assert connection.scalar(query, {"id": staged_id}) == FINGERPRINT
    assert _refused(migrated_engine, change, {"id": staged_id, "fingerprint": "c" * 64}) == (
        "23514",
        "chk_staged_source_files_layout_fingerprint",
    )
