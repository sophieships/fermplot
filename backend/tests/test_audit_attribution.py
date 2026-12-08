"""Audit attribution can name a receipt that the ledger outlives."""

from uuid import uuid4

import pytest
from sqlalchemy import text

from tests.migration_fixtures import migrated_engine as migrated_engine

pytestmark = pytest.mark.integration


def test_audit_attribution_does_not_require_a_receipt_row(migrated_engine):
    principal, receipt = uuid4(), uuid4()
    with migrated_engine.begin() as connection:
        connection.execute(
            text("""
                INSERT INTO audit_logs (actor, action, target_type, target_id, principal_id, receipt_id)
                VALUES ('Operator', 'update', 'run', 'attributed run', :principal, :receipt),
                       ('System', 'update', 'run', 'unattributed run', NULL, NULL)
            """),
            {"principal": principal, "receipt": receipt},
        )
    with migrated_engine.connect() as connection:
        assert connection.execute(
            text("SELECT principal_id, receipt_id FROM audit_logs ORDER BY target_id")
        ).all() == [(principal, receipt), (None, None)]
