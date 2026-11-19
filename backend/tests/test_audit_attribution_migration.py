"""Revision audit_attribution_20261119_01 names the principal and receipt on audit rows."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "drop_affected_ids_20261116_01"
REVISION = "audit_attribution_20261119_01"

_INSERT_OLD = text(
    "INSERT INTO audit_logs (actor, action, target_type, target_id)"
    " VALUES ('Synthetic operator', 'update', 'run', 'before')"
)
_INSERT_NEW = text(
    "INSERT INTO audit_logs (actor, action, target_type, target_id, principal_id, receipt_id)"
    " VALUES ('Synthetic operator', 'update', 'run', 'after', :principal_id, :receipt_id)"
)
_ROWS = text("SELECT to_jsonb(entry) FROM audit_logs AS entry ORDER BY id")
_LINKS = {"principal_id", "receipt_id"}


def test_old_rows_stay_unattributed_and_a_receipt_needs_no_receipt_row(guarded_database):
    target = prepared_target(guarded_database, "audit_attribution", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(_INSERT_OLD)
            (before,) = connection.execute(_ROWS).scalars().all()

        upgraded = _alembic(target, "upgrade", REVISION)
        assert upgraded.returncode == 0, upgraded.stderr
        principal_id, receipt_id = uuid4(), uuid4()
        with engine.begin() as connection:
            connection.execute(
                _INSERT_NEW, {"principal_id": principal_id, "receipt_id": receipt_id}
            )
            old, new = connection.execute(_ROWS).scalars().all()
        assert old == {**before, "principal_id": None, "receipt_id": None}
        assert (new["principal_id"], new["receipt_id"]) == (str(principal_id), str(receipt_id))

        downgraded = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgraded.returncode == 0, downgraded.stderr
        with engine.connect() as connection:
            restored = connection.execute(_ROWS).scalars().all()
        assert restored == [before, {key: value for key, value in new.items() if key not in _LINKS}]
    finally:
        engine.dispose()
