"""Revision compressed_chunks_20261119_01 lets a retained blob be stored as format version 2."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.services import retained_input_files
from app.services.catalogue_readiness import catalogue_snapshot, load_bounded_catalogue
from tests.migration_fixtures import _alembic
from tests.migration_fixtures import migrated_engine as migrated_engine
from tests.retained_execution_fixtures import prepare, publish
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.retained_replay import replay_retained_scalar

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "pointer_order_20261119_01"
_FORMATS = text(
    "SELECT b.format_version FROM scientific_blobs AS b"
    " JOIN scientific_manifest_chunks AS c ON c.blob_id = b.id"
    " WHERE c.manifest_id = :manifest"
)
_AS_VERSION_2 = text(
    "INSERT INTO scientific_blobs"
    " (workspace_id, sha256, byte_length, storage_key, format_version, creating_reservation_id)"
    " SELECT b.workspace_id, repeat('e', 64), b.byte_length, b.storage_key || '.v2', 2,"
    " b.creating_reservation_id FROM scientific_blobs AS b"
    " JOIN scientific_manifest_chunks AS c ON c.blob_id = b.id"
    " WHERE c.manifest_id = :manifest LIMIT 1"
)


def _formats(engine, published) -> set[int]:
    with engine.connect() as connection:
        return set(connection.execute(_FORMATS, {"manifest": published.manifest_id}).scalars())


def _replayed(fixture, published):
    return replay_retained_scalar(
        fixture.engine,
        fixture.actor,
        published.execution_id,
        storage_root=fixture.root,
        checkpoint=lambda: None,
    )


def _migrate(target, *arguments: str) -> str:
    migrated = _alembic(target, *arguments)
    assert migrated.returncode == 0, migrated.stderr
    return migrated.stdout


def test_version_1_chunks_survive_the_upgrade_and_version_2_chunks_block_the_downgrade(
    scalar_fixture, guarded_database, migrated_engine, monkeypatch
):
    fixture = scalar_fixture
    with monkeypatch.context() as patch:
        patch.setattr(retained_input_files, "encode_chunk", lambda records: (1, records))
        before, before_guard = prepare(fixture)
        uncompressed = publish(fixture, before, before_guard)
    _migrate(guarded_database, "downgrade", PREVIOUS_REVISION)
    assert _formats(migrated_engine, uncompressed) == {1}
    with migrated_engine.connect() as connection:
        connection.execute(text("ALTER TABLE scientific_blobs DISABLE TRIGGER USER"))
        with pytest.raises(IntegrityError, match="chk_scientific_blob_size"):
            connection.execute(_AS_VERSION_2, {"manifest": uncompressed.manifest_id})

    _migrate(guarded_database, "upgrade", "head")
    checked = _alembic(guarded_database, "check")
    assert checked.returncode == 0, checked.stdout + checked.stderr
    _migrate(guarded_database, "downgrade", PREVIOUS_REVISION)
    _migrate(guarded_database, "upgrade", "head")

    assert _formats(migrated_engine, uncompressed) == {1}
    assert _replayed(fixture, uncompressed) == before.context.result
    with Session(fixture.engine) as db:
        catalog = catalogue_snapshot(*load_bounded_catalogue(db))
    fixture.plan = fixture.plan.model_copy(
        update={"expected_catalogue_digest": catalog["catalogue_digest"]}
    )
    prepared, guard = prepare(fixture)
    compressed = publish(fixture, prepared, guard)
    assert _formats(migrated_engine, compressed) == {2}
    assert _replayed(fixture, compressed) == _replayed(fixture, uncompressed)
    with monkeypatch.context() as patch:
        patch.setattr(retained_input_files, "encode_chunk", lambda records: (3, b"3" + records))
        with pytest.raises(IntegrityError, match="chk_scientific_blob_size"):
            prepare(fixture)

    current = _migrate(guarded_database, "current")
    refused = _alembic(guarded_database, "downgrade", PREVIOUS_REVISION)
    assert refused.returncode != 0
    assert "chk_scientific_blob_size" in refused.stderr
    assert _migrate(guarded_database, "current") == current
