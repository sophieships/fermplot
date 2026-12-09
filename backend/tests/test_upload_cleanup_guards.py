"""Database enforcement of durable upload cleanup failures."""

from uuid import uuid4

import pytest
from sqlalchemy import text

from tests.migration_fixtures import _refused
from tests.migration_fixtures import migrated_engine as migrated_engine

pytestmark = pytest.mark.integration


_WORKSPACE = "INSERT INTO workspaces (id, slug, name) VALUES (:id, :slug, :slug)"
_CAPACITY = (
    "INSERT INTO retained_storage_capacity "
    "(id, volume_device, minimum_free_bytes, reserved_bytes, measurement_digest) "
    "VALUES (1, 1, 0, 10, repeat('a', 64))"
)
_RESERVATION = (
    "INSERT INTO scientific_storage_reservations "
    "(id, workspace_id, request_id, attempt_id, purpose, byte_ceiling, remaining_bytes) "
    "VALUES (:id, :workspace, :request, :request, 'upload', 10, 10)"
)
_FAILURE = (
    "INSERT INTO upload_cleanup_failures (reservation_id, workspace_id, path) "
    "VALUES (:reservation, :workspace, :path)"
)


def test_cleanup_failures_are_unique_and_share_the_reservations_workspace(migrated_engine):
    owner, other, reservation, request = uuid4(), uuid4(), uuid4(), uuid4()
    failed = {"reservation": reservation, "workspace": owner, "path": f"{request}/data.csv"}
    with migrated_engine.begin() as connection:
        connection.execute(text(_WORKSPACE), {"id": owner, "slug": "cleanup-owner"})
        connection.execute(text(_WORKSPACE), {"id": other, "slug": "cleanup-other"})
        connection.execute(text(_CAPACITY))
        connection.execute(
            text(_RESERVATION), {"id": reservation, "workspace": owner, "request": request}
        )
        connection.execute(text(_FAILURE), failed)
    foreign = {**failed, "workspace": other, "path": "other.csv"}
    assert _refused(migrated_engine, _FAILURE, foreign) == (
        "23503",
        "fk_upload_cleanup_failures_reservation_owner",
    )
    assert _refused(migrated_engine, _FAILURE, failed)[0] == "23505"
