"""Safety boundaries for the isolated Linux containment launcher."""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from app.db import test_database

from app.db import export_containment, response_containment as runner
from app.db.test_database import (
    TestDatabaseSafetyError as DatabaseSafetyError,
    validate_test_database_environment,
)


def _environment(host="localhost"):
    return {
        "TEST_DATABASE_URL": f"postgresql+psycopg://app:a%40b@{host}:5532/fermplot_test_fb?application_name=app_test",
        "TEST_MIGRATION_DATABASE_URL": f"postgresql+psycopg://owner:c%2Fd@{host}:5532/fermplot_test_fb?application_name=owner_test",
    }


@pytest.mark.parametrize("host, expected", [("localhost", "host.docker.internal"), ("db.example", "db.example")])
def test_container_urls_preserve_distinct_credentials_queries_and_sibling(host, expected):
    env = _environment(host)
    source = validate_test_database_environment(env)
    owned = source.for_sibling_database("fermplot_test_fb_containment_abcdef123456")
    translated = runner.container_config(owned, env)
    app = make_url(translated.database_url)
    owner = make_url(translated.migration_database_url)
    assert (app.host, app.port, app.database) == (expected, 5532, owned.target.database)
    assert (app.username, app.password, app.query["application_name"]) == ("app", "a@b", "app_test")
    assert (owner.username, owner.password, owner.query["application_name"]) == ("owner", "c/d", "owner_test")


@pytest.mark.parametrize("runner", [runner, export_containment])
def test_launcher_refuses_existing_database_without_reset_or_adoption(monkeypatch, runner):
    commands = []
    monkeypatch.setattr(runner, "_docker", lambda *args, **kwargs: commands.append(args))
    monkeypatch.setattr(runner, "create_test_database", lambda config: False)
    monkeypatch.setattr(runner, "_drop_owned_database", lambda config: pytest.fail("must not drop unowned database"))
    with pytest.raises(DatabaseSafetyError, match="refusing to adopt or reset"):
        runner.run_container(_environment())
    assert [command[:2] for command in commands] == [("build", "--target"), ("image", "rm")]


@pytest.mark.parametrize("runner", [runner, export_containment])
def test_each_run_owns_unique_resources_and_cleans_container_before_database(monkeypatch, runner):
    commands = []
    created = []
    dropped = []
    monkeypatch.setattr(runner, "_docker", lambda *args, **kwargs: commands.append((args, kwargs)))
    monkeypatch.setattr(runner, "create_test_database", lambda config: created.append(config) or True)
    monkeypatch.setattr(runner, "_drop_owned_database", lambda config: dropped.append(config) or commands.append((("drop-db",), {})))
    monkeypatch.setattr(runner.subprocess, "run", lambda *args, **kwargs: SimpleNamespace(returncode=1))
    assert runner.run_container(_environment()) == 1
    assert runner.run_container(_environment()) == 1
    assert created == dropped and created[0].target != created[1].target
    assert all(item.target.database.startswith("fermplot_test_fb_containment_") for item in created)
    create_commands = [(args, kwargs) for args, kwargs in commands if args[0] == "create"]
    assert create_commands[0][0][2] != create_commands[1][0][2]
    for args, kwargs in create_commands:
        assert all("postgresql" not in arg for arg in args)
        assert "host.docker.internal" in kwargs["environ"]["TEST_DATABASE_URL"]
    for index, (args, _) in enumerate(commands):
        if args == ("drop-db",):
            assert commands[index - 1][0][:2] in {("rm", "-f"), ("volume", "rm")}
            assert commands[index + 1][0][:2] == ("image", "rm")


@pytest.mark.integration
def test_failed_export_keeps_another_runs_database_and_connection(guarded_database, monkeypatch):
    base = guarded_database.for_sibling_database(f"fermplot_test_export_{uuid4().hex[:12]}")
    worker = base.for_sibling_database(f"{base.target.database}_gw0")
    for config in (base, worker):
        test_database.create_test_database(config)
    engine = create_engine(worker.migration_database_url)
    launched = []

    def docker(*args, **kwargs):
        if args[0] == "create":
            owned = validate_test_database_environment(kwargs["environ"])
            launched.append(owned.target.database)
            assert owned.target.database != base.target.database

    monkeypatch.setattr(export_containment, "_docker", docker)
    monkeypatch.setattr(export_containment.subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=2))
    try:
        with test_database.own_test_database(base), engine.connect() as connection:
            assert connection.scalar(text("SELECT 42")) == 42
            assert export_containment.run_container(base.child_environment()) == 2
            assert connection.scalar(text("SELECT 42")) == 42
            remaining = {name for name, _ in test_database.list_disposable_databases(base)}
            assert {base.target.database, worker.target.database} <= remaining
            assert len(launched) == 1 and launched[0] not in remaining
    finally:
        engine.dispose()
        test_database.drop_disposable_databases(base, [base.target.database, worker.target.database])
