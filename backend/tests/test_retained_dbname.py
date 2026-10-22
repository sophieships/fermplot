"""Retained dump and restore argv: no password and no secret DSN query parameter."""

import pytest
from sqlalchemy.engine import make_url

from app.db.client_dsn import OperatorDatabaseError
from app.services.retained_backup import dump_command
from app.services.retained_restore import restore_command


def _dump(url):
    return dump_command(url, snapshot="00000003-00000002-1", output="/b/database.dump")


def _restore(url):
    return restore_command(url, dump_path="/b/database.dump", list_path="/l/restore.list")


@pytest.mark.parametrize("build", [_dump, _restore])
def test_retained_client_refuses_a_secret_query_parameter(build):
    url = make_url("postgresql+psycopg://app:pw@db:5432/fp?sslpassword=secret&sslmode=require")

    with pytest.raises(OperatorDatabaseError, match="sslpassword"):
        build(url)


@pytest.mark.parametrize("build", [_dump, _restore])
def test_retained_client_keeps_sslmode_and_drops_the_password(build):
    command = build(make_url("postgresql+psycopg://app:pw@db:5432/fp?sslmode=require"))

    dbname = make_url(command[command.index("--dbname") + 1])
    assert dbname.query == {"sslmode": "require"}
    assert dbname.password is None
    assert all("pw" not in argument for argument in command)
