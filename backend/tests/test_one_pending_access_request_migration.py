"""Revision access_pending_20261107_01 keeps the newest pending request per address."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, _refused, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "session_revocation_20261107_01"
PENDING_REVISION = "access_pending_20261107_01"

# name: (email, status, created_at)
REQUESTS = {
    "oldest": ("ada@example.com", "pending", "2026-10-01T00:00:00Z"),
    "older": (" ADA@example.com", "pending", "2026-10-02T00:00:00Z"),
    "newest": ("Ada@Example.com", "pending", "2026-10-03T00:00:00Z"),
    "approved": ("ada@example.com", "approved", "2026-09-01T00:00:00Z"),
    "other": ("grace@example.com", "pending", "2026-10-01T00:00:00Z"),
}
_INSERT = (
    "INSERT INTO access_requests (id, email, display_name, status, created_at) "
    "VALUES (:id, :email, 'Synthetic requester', :status, :created_at)"
)


def _seed(engine) -> dict[str, object]:
    ids = {name: uuid4() for name in REQUESTS}
    with engine.begin() as connection:
        for name, (email, status, created_at) in REQUESTS.items():
            connection.execute(
                text(_INSERT),
                {"id": ids[name], "email": email, "status": status, "created_at": created_at},
            )
    return ids


def _decisions(engine, ids) -> dict[str, tuple[str, bool]]:
    with engine.connect() as connection:
        rows = {
            row.id: (row.status, row.decided_at is not None)
            for row in connection.execute(
                text("SELECT id, status, decided_at FROM access_requests")
            )
        }
    return {name: rows[request_id] for name, request_id in ids.items()}


def test_older_duplicate_pending_requests_are_declined_and_a_new_one_is_refused(
    guarded_database,
):
    target = prepared_target(guarded_database, "access_pending", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        ids = _seed(engine)

        upgrade = _alembic(target, "upgrade", PENDING_REVISION)
        assert upgrade.returncode == 0, upgrade.stderr
        assert _decisions(engine, ids) == {
            "oldest": ("declined", True),
            "older": ("declined", True),
            "newest": ("pending", False),
            "approved": ("approved", False),
            "other": ("pending", False),
        }
        assert _refused(
            engine,
            _INSERT,
            {
                "id": uuid4(),
                "email": "ada@example.com ",
                "status": "pending",
                "created_at": "2026-10-04T00:00:00Z",
            },
        ) == ("23505", "uq_access_requests_pending_email")

        downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgrade.returncode == 0, downgrade.stderr
        again = _alembic(target, "upgrade", PENDING_REVISION)
        assert again.returncode == 0, again.stderr
    finally:
        engine.dispose()
