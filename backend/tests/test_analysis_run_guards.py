"""Database enforcement of analysis run status."""

from uuid import uuid4

import pytest

from tests.migration_fixtures import _refused
from tests.migration_fixtures import migrated_engine as migrated_engine

pytestmark = pytest.mark.integration


_INSERT = (
    "INSERT INTO analysis_runs (id, workspace_id, analysis_type, method_version, status) "
    "SELECT :id, id, 'growth_rate', 'legacy:v1', :status FROM workspaces ORDER BY slug LIMIT 1"
)
_REFUSED = ("23514", "chk_analysis_runs_status")


def test_the_database_refuses_an_analysis_run_status_outside_the_vocabulary(migrated_engine):
    for status in ("failed", "running", "Completed", ""):
        assert _refused(migrated_engine, _INSERT, {"id": uuid4(), "status": status}) == _REFUSED, (
            status
        )
