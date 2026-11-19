"""Revision cleanup_failures_20261119_01 keeps failed upload cleanups on the reservation."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, _refused, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "assay_censoring_20261118_01"
FAILURES_REVISION = "cleanup_failures_20261119_01"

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
_AUDIT = (
    "INSERT INTO audit_logs (actor, action, target_type, target_id, workspace_id, after_json) "
    "VALUES ('system', 'delete', 'upload', :request, :workspace, "
    "jsonb_build_object('outcome', CAST(:outcome AS text), 'path', CAST(:path AS text)))"
)
_FAILURE = (
    "INSERT INTO upload_cleanup_failures (reservation_id, workspace_id, path) "
    "VALUES (:reservation, :workspace, :path)"
)


def _failures(engine) -> list[tuple]:
    with engine.connect() as connection:
        return sorted(
            connection.execute(
                text("SELECT reservation_id, workspace_id, path FROM upload_cleanup_failures")
            ).all()
        )


def _table(engine) -> bool:
    with engine.connect() as connection:
        found = connection.execute(text("SELECT to_regclass('public.upload_cleanup_failures')"))
        return found.scalar_one() is not None


def test_audit_named_cleanup_failures_move_onto_their_same_workspace_reservation(
    guarded_database,
):
    target = prepared_target(guarded_database, "upload_cleanup_failures", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        owner, other, reservation, request = uuid4(), uuid4(), uuid4(), uuid4()
        failed = f"{request}/data.csv"
        with engine.begin() as connection:
            connection.execute(text(_WORKSPACE), {"id": owner, "slug": "cleanup-owner"})
            connection.execute(text(_WORKSPACE), {"id": other, "slug": "cleanup-other"})
            connection.execute(text(_CAPACITY))
            connection.execute(
                text(_RESERVATION), {"id": reservation, "workspace": owner, "request": request}
            )
            for workspace, outcome, path in (
                (owner, "cleanup_failed", failed),
                (owner, "cleanup_failed", failed),
                (owner, "cleanup_failed", f"{request}_k3j.csv.tmp"),
                (owner, "removed", f"{request}_staged"),
                (other, "cleanup_failed", f"{request}/other.csv"),
            ):
                connection.execute(
                    text(_AUDIT),
                    {
                        "request": str(request),
                        "workspace": workspace,
                        "outcome": outcome,
                        "path": path,
                    },
                )
        moved = [
            (reservation, owner, failed),
            (reservation, owner, f"{request}_k3j.csv.tmp"),
        ]

        upgrade = _alembic(target, "upgrade", FAILURES_REVISION)
        assert upgrade.returncode == 0, upgrade.stderr
        assert _failures(engine) == sorted(moved)

        foreign = {"reservation": reservation, "workspace": other, "path": "x.csv"}
        assert _refused(engine, _FAILURE, foreign) == (
            "23503",
            "fk_upload_cleanup_failures_reservation_owner",
        )
        repeated = {"reservation": reservation, "workspace": owner, "path": failed}
        assert _refused(engine, _FAILURE, repeated)[0] == "23505"

        downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgrade.returncode == 0, downgrade.stderr
        assert not _table(engine)
        again = _alembic(target, "upgrade", FAILURES_REVISION)
        assert again.returncode == 0, again.stderr
        assert _failures(engine) == sorted(moved)
    finally:
        engine.dispose()
