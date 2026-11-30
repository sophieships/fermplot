"""A test database copy between two servers is refused before any connection."""

import pytest

from app.db.test_database import (
    TestDatabaseSafetyError as DatabaseSafetyError,
)
from app.db.test_database import (
    copy_test_database,
    derive_worker_database_configs,
    validate_test_database_environment,
)


@pytest.mark.parametrize("server", ["otherhost:5532", "localhost:5533"], ids=["host", "port"])
def test_copy_from_a_template_on_another_server_is_refused_without_connecting(monkeypatch, server):
    def config(authority: str):
        return validate_test_database_environment(
            {
                "TEST_DATABASE_URL": f"postgresql+psycopg://app:app@{authority}/fermplot_test",
                "TEST_MIGRATION_DATABASE_URL": (
                    f"postgresql+psycopg://owner:owner@{authority}/fermplot_test"
                ),
            }
        )

    working, _ = derive_worker_database_configs(config("localhost:5532"), "gw0")
    _, template = derive_worker_database_configs(config(server), "gw0")
    monkeypatch.setattr(
        "psycopg.connect", lambda *args, **kwargs: pytest.fail("unsafe copy opened a socket")
    )

    with pytest.raises(DatabaseSafetyError, match="share a host and port"):
        copy_test_database(target=working, source=template)
