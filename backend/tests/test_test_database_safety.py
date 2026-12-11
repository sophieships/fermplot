"""Tests for the disposable integration-database guard."""

from __future__ import annotations

import json
import os
import select
import subprocess
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

import pytest
from psycopg import sql

from app.db import test_database
from app.db.test_database import (
    TestDatabaseSafetyError as DatabaseSafetyError,
)
from app.db.test_database import (
    copy_test_database,
    create_test_database,
    derive_worker_database_configs,
    list_disposable_databases,
    prune_sibling_databases,
    sibling_database_names,
    validate_test_database_environment,
    validate_test_upload_storage_path,
)

pytestmark = pytest.mark.core

BACKEND_ROOT = Path(__file__).resolve().parents[1]
APP_URL = "postgresql+psycopg://app:app@localhost:5532/fermplot_test"
OWNER_URL = "postgresql+psycopg://owner:owner@localhost:5532/fermplot_test"


def _environment(**overrides: str) -> dict[str, str]:
    return {
        "TEST_DATABASE_URL": APP_URL,
        "TEST_MIGRATION_DATABASE_URL": OWNER_URL,
        **overrides,
    }


@pytest.mark.parametrize(
    ("variable_name", "value"),
    [
        ("TEST_DATABASE_URL", ""),
        ("TEST_MIGRATION_DATABASE_URL", ""),
        ("TEST_DATABASE_URL", "sqlite:///fermplot_test"),
        (
            "TEST_DATABASE_URL",
            "postgresql+psycopg://app:app@localhost:5532/fermplot",
        ),
        (
            "TEST_DATABASE_URL",
            "postgresql+psycopg://app:app@localhost:5532/postgres",
        ),
        (
            "TEST_DATABASE_URL",
            "postgresql+psycopg://app:app@localhost:5532/template1",
        ),
        (
            "TEST_DATABASE_URL",
            "postgresql+psycopg://app:app@localhost:5532/%66ermplot",
        ),
        (
            "TEST_DATABASE_URL",
            "postgresql+psycopg://app:app@localhost:5532/fermplot_test?host=prod",
        ),
        (
            "TEST_DATABASE_URL",
            ("postgresql+psycopg://app:app@localhost:5532/fermplot_test?hostaddr=203.0.113.10"),
        ),
        (
            "TEST_DATABASE_URL",
            "postgresql+psycopg://app:app@localhost:5532/fermplot_test?dbname=fermplot",
        ),
    ],
)
def test_rejects_missing_aliased_or_protected_urls(variable_name, value):
    with pytest.raises(DatabaseSafetyError):
        validate_test_database_environment(_environment(**{variable_name: value}))


def test_accepts_encoded_test_name_and_non_routing_query_parameters():
    config = validate_test_database_environment(
        _environment(
            TEST_DATABASE_URL=(
                "postgresql+psycopg://app:app@localhost:5532/fermplot%5Ftest?sslmode=disable"
            ),
            TEST_MIGRATION_DATABASE_URL=(
                "postgresql+psycopg://owner:owner@localhost:5532/fermplot%5Ftest?sslmode=disable"
            ),
        )
    )

    assert config.target.database == "fermplot_test"


@pytest.mark.parametrize(
    "migration_url",
    [
        "postgresql+psycopg://owner:owner@elsewhere:5532/fermplot_test",
        "postgresql+psycopg://owner:owner@localhost:5544/fermplot_test",
        "postgresql+psycopg://owner:owner@localhost:5532/fermplot_test_other",
    ],
)
def test_rejects_mismatched_app_and_migration_targets(migration_url):
    with pytest.raises(DatabaseSafetyError, match="same host, port, and database"):
        validate_test_database_environment(_environment(TEST_MIGRATION_DATABASE_URL=migration_url))


@pytest.mark.parametrize("configured_name", ["DEVELOPMENT_DATABASE_URL", "DEMO_DATABASE_URL"])
def test_rejects_a_configured_non_test_target(configured_name):
    with pytest.raises(DatabaseSafetyError, match=configured_name):
        validate_test_database_environment(_environment(**{configured_name: OWNER_URL}))


def test_ci_does_not_bypass_validation():
    with pytest.raises(DatabaseSafetyError):
        validate_test_database_environment(
            {
                "CI": "true",
                "DATABASE_URL": OWNER_URL,
                "TEST_DATABASE_URL": "",
                "TEST_MIGRATION_DATABASE_URL": "",
            }
        )


def test_child_environment_replaces_ambient_database_urls():
    config = validate_test_database_environment(_environment())

    child = config.child_environment(
        {
            "DATABASE_URL": "postgresql://dev:dev@localhost/fermplot",
            "MIGRATION_DATABASE_URL": "postgresql://dev:dev@localhost/fermplot",
        }
    )

    assert child["DATABASE_URL"] == APP_URL
    assert child["MIGRATION_DATABASE_URL"] == OWNER_URL


def test_child_environment_removes_libpq_routing_aliases():
    config = validate_test_database_environment(_environment())
    ambient = {
        "PGDATABASE": "fermplot",
        "PGHOST": "production",
        "PGHOSTADDR": "203.0.113.10",
        "PGPASSFILE": "/tmp/production.pgpass",
        "PGPASSWORD": "production",
        "PGPORT": "6432",
        "PGSERVICE": "production",
        "PGSERVICEFILE": "/tmp/pg_service.conf",
        "PGUSER": "production",
    }

    child = config.child_environment(ambient)

    assert not set(ambient).intersection(child)


@pytest.mark.parametrize(
    ("worker_id", "working_name", "template_name"),
    [
        (None, "fermplot_test", "fermplot_test_template"),
        ("master", "fermplot_test", "fermplot_test_template"),
        ("gw0", "fermplot_test_gw0", "fermplot_test_gw0_template"),
        ("gw19", "fermplot_test_gw19", "fermplot_test_gw19_template"),
    ],
)
def test_derives_worker_private_database_pair(worker_id, working_name, template_name):
    config = validate_test_database_environment(
        _environment(
            TEST_DATABASE_URL=f"{APP_URL}?sslmode=disable",
            TEST_MIGRATION_DATABASE_URL=f"{OWNER_URL}?sslmode=disable",
        )
    )

    working, template = derive_worker_database_configs(config, worker_id)

    assert working.target.database == working_name
    assert template.target.database == template_name
    assert "sslmode=disable" in working.database_url
    assert "sslmode=disable" in template.migration_database_url


@pytest.mark.parametrize(
    "worker_id",
    ["gw", "gw-1", "GW0", "worker0", "gw0_template", "../gw0", ""],
)
def test_rejects_malformed_worker_ids(worker_id):
    config = validate_test_database_environment(_environment())

    with pytest.raises(DatabaseSafetyError, match="PYTEST_XDIST_WORKER"):
        derive_worker_database_configs(config, worker_id)


def test_rejects_derived_names_past_postgres_identifier_limit():
    suffix = "a" * 48
    config = validate_test_database_environment(
        _environment(
            TEST_DATABASE_URL=APP_URL.replace("fermplot_test", f"fermplot_test_{suffix}"),
            TEST_MIGRATION_DATABASE_URL=OWNER_URL.replace(
                "fermplot_test", f"fermplot_test_{suffix}"
            ),
        )
    )

    with pytest.raises(DatabaseSafetyError, match="PostgreSQL-safe"):
        derive_worker_database_configs(config, "gw0")


def test_copy_terminates_target_and_source_and_quotes_identifiers(monkeypatch):
    config = validate_test_database_environment(_environment())
    working, template = derive_worker_database_configs(config, "gw0")
    executions = []

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, statement, parameters=None):
            executions.append((statement, parameters))

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def cursor(self):
            return Cursor()

    monkeypatch.setattr("psycopg.connect", lambda *args, **kwargs: Connection())

    copy_test_database(target=working, source=template)

    assert executions[0][1] == (working.target.database,)
    assert executions[1][1] == (template.target.database,)
    assert all(isinstance(statement, sql.Composed) for statement, _ in executions[2:])
    assert all(not isinstance(statement, str) for statement, _ in executions[2:])


def test_copy_rejects_another_workers_template_without_connecting(monkeypatch):
    config = validate_test_database_environment(_environment())
    working, _ = derive_worker_database_configs(config, "gw0")
    wrong_template = config.for_sibling_database("fermplot_test_gw1_template")
    monkeypatch.setattr(
        "psycopg.connect",
        lambda *args, **kwargs: pytest.fail("unsafe copy opened a socket"),
    )

    with pytest.raises(DatabaseSafetyError, match="must extend"):
        copy_test_database(target=working, source=wrong_template)


@pytest.mark.parametrize("direction", ["snapshot", "restore"])
def test_copy_rejects_another_workers_snapshot_without_connecting(monkeypatch, direction):
    config = validate_test_database_environment(_environment())
    working, _ = derive_worker_database_configs(config, "gw0")
    other_worker = config.for_sibling_database("fermplot_test_gw1_series")
    pair = (other_worker, working) if direction == "snapshot" else (working, other_worker)
    monkeypatch.setattr(
        "psycopg.connect",
        lambda *args, **kwargs: pytest.fail("unsafe copy opened a socket"),
    )

    with pytest.raises(DatabaseSafetyError, match="must extend"):
        copy_test_database(target=pair[0], source=pair[1])


@pytest.mark.parametrize("worker_name", ["fermplot_test_gw0", "fermplot_test_gw0_template"])
@pytest.mark.parametrize("direction", ["into base", "from base"])
def test_copy_rejects_base_and_worker_databases_without_connecting(
    monkeypatch, worker_name, direction
):
    config = validate_test_database_environment(_environment())
    worker = config.for_sibling_database(worker_name)
    pair = (config, worker) if direction == "into base" else (worker, config)
    monkeypatch.setattr(
        "psycopg.connect",
        lambda *args, **kwargs: pytest.fail("unsafe copy opened a socket"),
    )

    with pytest.raises(DatabaseSafetyError, match="must extend"):
        copy_test_database(target=pair[0], source=pair[1])


def test_direct_lifecycle_scrubs_and_restores_libpq_routing(monkeypatch):
    config = validate_test_database_environment(_environment())
    monkeypatch.setenv("PGHOSTADDR", "203.0.113.10")
    observed_hostaddr = []

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, *args, **kwargs):
            return None

        def fetchone(self):
            return (1,)

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def cursor(self):
            return Cursor()

    def connect(*args, **kwargs):
        observed_hostaddr.append(os.getenv("PGHOSTADDR"))
        return Connection()

    monkeypatch.setattr("psycopg.connect", connect)

    assert create_test_database(config) is False
    assert observed_hostaddr == [None]
    assert os.environ["PGHOSTADDR"] == "203.0.113.10"


def test_cli_rejects_ambient_database_alias_without_running_child(tmp_path):
    marker = tmp_path / "child-ran"
    child = f"from pathlib import Path; Path({str(marker)!r}).touch()"
    environment = os.environ.copy()
    environment.update(
        {
            "CI": "true",
            "DATABASE_URL": OWNER_URL,
            "MIGRATION_DATABASE_URL": OWNER_URL,
        }
    )
    environment.pop("TEST_DATABASE_URL", None)
    environment.pop("TEST_MIGRATION_DATABASE_URL", None)

    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "app.db.test_database",
            "run",
            "--",
            sys.executable,
            "-c",
            child,
        ],
        cwd=BACKEND_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 2
    assert "ambient DATABASE_URL values are never used" in completed.stderr
    assert not marker.exists()


@pytest.mark.integration
def test_cli_exports_validated_urls_to_child(tmp_path, guarded_database):
    output = tmp_path / "environment.json"
    child = (
        "import json, os; "
        f"open({str(output)!r}, 'w').write(json.dumps({{"
        "'database': os.environ['DATABASE_URL'], "
        "'migration': os.environ['MIGRATION_DATABASE_URL'], "
        "'hostaddr': os.environ.get('PGHOSTADDR')"
        "}))"
    )
    environment = os.environ.copy()
    environment.update(guarded_database.child_environment())
    environment.update(
        {
            "DATABASE_URL": "postgresql://dev:dev@localhost/fermplot",
            "MIGRATION_DATABASE_URL": "postgresql://dev:dev@localhost/fermplot",
            "PGHOSTADDR": "203.0.113.10",
        }
    )

    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "app.db.test_database",
            "run",
            "--",
            sys.executable,
            "-c",
            child,
        ],
        cwd=BACKEND_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    assert json.loads(output.read_text()) == {
        "database": guarded_database.database_url,
        "migration": guarded_database.migration_database_url,
        "hostaddr": None,
    }


def test_validation_does_not_open_a_socket(monkeypatch):
    def fail_connect(*args, **kwargs):
        raise AssertionError("validation attempted a database connection")

    monkeypatch.setattr("psycopg.connect", fail_connect)

    config = validate_test_database_environment(_environment())

    assert config.target.database == "fermplot_test"


def test_acceptance_upload_storage_is_limited_to_owned_temp_directory(tmp_path):
    accepted = Path(tempfile.gettempdir()) / "fermplot-acceptance-uploads-example"

    assert validate_test_upload_storage_path(str(accepted)) == accepted.resolve()

    with pytest.raises(DatabaseSafetyError, match="absolute path"):
        validate_test_upload_storage_path("fermplot-acceptance-uploads-relative")
    with pytest.raises(DatabaseSafetyError, match="system temp root"):
        validate_test_upload_storage_path(str(tmp_path / "fermplot-acceptance-uploads-nested"))


def test_prune_claims_only_the_configured_base_siblings():
    config = validate_test_database_environment(_environment())

    siblings = sibling_database_names(
        config,
        [
            "fermplot",
            "fermplot_dev",
            "postgres",
            "template1",
            "Fermplot_Test_gw0",
            "fermplot_test",
            "fermplot_test_template",
            "fermplot_test_gw0",
            "fermplot_test_gw0_template",
            "fermplot_test_gw1_stale",
            "fermplot_test_gw1_forward",
            "fermplot_test_other",
            "fermplot_test_other_gw0",
            "fermplot_test_other_gw0_template",
        ],
    )

    assert siblings == (
        "fermplot_test_gw0",
        "fermplot_test_gw0_template",
        "fermplot_test_gw1_forward",
        "fermplot_test_gw1_stale",
        "fermplot_test_template",
    )


def test_prune_classifies_a_worker_name_at_the_identifier_limit():
    base = f"fermplot_test_{'a' * 45}"
    config = validate_test_database_environment(_environment()).for_sibling_database(base)
    worker = f"{base}_gw0"

    assert sibling_database_names(config, [base, worker, f"{worker}_template"]) == (worker,)


@pytest.mark.parametrize(
    "database_name",
    [
        "fermplot",
        "fermplot_dev",
        "postgres",
        "template0",
        "template1",
        "fermplot_test_gw0-drop",
        "fermplot_test_GW0",
        "fermplot_testing_gw0",
        "fermplot_test_other_gw0",
        "fermplot_test",
    ],
)
def test_prune_never_claims_a_foreign_or_guard_failing_name(database_name):
    config = validate_test_database_environment(_environment())

    assert sibling_database_names(config, [database_name]) == ()


def test_all_test_databases_lists_without_dropping_unless_confirmed(monkeypatch, capsys):
    monkeypatch.setenv("TEST_DATABASE_URL", APP_URL)
    monkeypatch.setenv("TEST_MIGRATION_DATABASE_URL", OWNER_URL)
    monkeypatch.delenv("DEVELOPMENT_DATABASE_URL", raising=False)
    monkeypatch.delenv("DEMO_DATABASE_URL", raising=False)
    listed = (("fermplot_test", "7583 kB"), ("fermplot_test_other_gw0", "10 MB"))
    dropped = []
    monkeypatch.setattr(test_database, "list_disposable_databases", lambda config: listed)
    monkeypatch.setattr(
        test_database,
        "drop_disposable_databases",
        lambda config, names: dropped.append(list(names)),
    )

    assert test_database.main(["prune", "--all-test-databases"]) == 0

    assert dropped == []
    output = capsys.readouterr().out
    assert "fermplot_test_other_gw0 10 MB" in output
    assert "nothing dropped" in output

    assert test_database.main(["prune", "--all-test-databases", "--yes"]) == 0

    assert dropped == [["fermplot_test", "fermplot_test_other_gw0"]]


@pytest.mark.integration
def test_prune_drops_the_bases_siblings_and_keeps_everything_else(guarded_database):
    base = guarded_database.for_sibling_database(f"{guarded_database.target.database}_pruned")
    siblings = [
        base.for_sibling_database(f"{base.target.database}_gw0"),
        base.for_sibling_database(f"{base.target.database}_gw0_template"),
    ]
    for config in [base, *siblings]:
        create_test_database(config)

    try:
        dropped = prune_sibling_databases(base)

        assert [name for name, _ in dropped] == [config.target.database for config in siblings]
        remaining = {name for name, _ in list_disposable_databases(base)}
        assert base.target.database in remaining
        assert guarded_database.target.database in remaining
        assert remaining.isdisjoint(config.target.database for config in siblings)
    finally:
        test_database.drop_disposable_databases(
            base, [config.target.database for config in [base, *siblings]]
        )


@pytest.mark.integration
def test_ownership_refuses_a_second_run_reset_and_prune_before_mutation(guarded_database, tmp_path):
    config = guarded_database.for_sibling_database(f"fermplot_test_lease_{uuid4().hex[:12]}")
    create_test_database(config)
    child_ran = tmp_path / "child-ran"
    command = [sys.executable, "-c", f"from pathlib import Path; Path({str(child_ran)!r}).touch()"]
    environment = config.child_environment()
    environment.pop("FERMPLOT_TEST_DATABASE_OWNER", None)
    cli = [sys.executable, "-m", "app.db.test_database"]
    try:
        with test_database.own_test_database(config):
            for target in (config, derive_worker_database_configs(config, "gw0")[0]):
                rejected = target.child_environment(environment)
                for action in (["reset"], ["prune"], ["run", "--reset", "--", *command]):
                    result = subprocess.run(
                        cli + action,
                        env=rejected,
                        cwd=BACKEND_ROOT,
                        capture_output=True,
                        check=False,
                        text=True,
                        timeout=10,
                    )
                    assert result.returncode == 2, result.stderr
                    assert "already has an active run" in result.stderr
                    assert not child_ran.exists()
            # A stub Bun gets acceptance past its Bun check on runners without Bun, so the
            # ownership refusal is what stops it.
            stub_bin = tmp_path / "bin"
            stub_bin.mkdir()
            (stub_bin / "bun").write_text("#!/bin/sh\nexit 1\n")
            (stub_bin / "bun").chmod(0o755)
            acceptance = subprocess.run(
                [sys.executable, "-m", "scripts.run_acceptance"],
                env=dict(environment, PATH=f"{stub_bin}{os.pathsep}{environment.get('PATH', '')}"),
                cwd=BACKEND_ROOT,
                capture_output=True,
                check=False,
                text=True,
                timeout=10,
            )
            assert acceptance.returncode == 2, acceptance.stderr
            assert "already has an active run" in acceptance.stderr
            expired = config.child_environment()
            token = json.loads(expired["FERMPLOT_TEST_DATABASE_OWNER"])
            token[2] = "1970-01-01T00:00:00+00:00"
            forged = dict(expired, FERMPLOT_TEST_DATABASE_OWNER=json.dumps(token))
            result = subprocess.run(
                cli + ["run", "--reset", "--", *command],
                env=forged,
                cwd=BACKEND_ROOT,
                capture_output=True,
                check=False,
                text=True,
                timeout=10,
            )
            assert result.returncode == 2 and "ownership has expired" in result.stderr
            assert not child_ran.exists()
        result = subprocess.run(
            cli + ["run", "--reset", "--", *command],
            env=expired,
            cwd=BACKEND_ROOT,
            capture_output=True,
            check=False,
            text=True,
            timeout=10,
        )
        assert result.returncode == 2 and "ownership has expired" in result.stderr
        assert not child_ran.exists()
        result = subprocess.run(
            cli + ["run", "--", *command],
            env=environment,
            cwd=BACKEND_ROOT,
            capture_output=True,
            check=False,
            text=True,
            timeout=10,
        )
        assert result.returncode == 0, result.stderr
        assert child_ran.exists()
    finally:
        test_database.drop_disposable_databases(config, [config.target.database])


@pytest.mark.integration
@pytest.mark.parametrize("child_owns", [False, True])
def test_killed_guard_keeps_live_children_fenced(guarded_database, child_owns):
    config = guarded_database.for_sibling_database(f"fermplot_test_lease_{uuid4().hex[:12]}")
    environment = config.child_environment()
    environment.pop("FERMPLOT_TEST_DATABASE_OWNER", None)
    child = """
import os, sys
from contextlib import nullcontext
from app.db.test_database import own_test_database, validate_test_database_environment
context = own_test_database(validate_test_database_environment()) if sys.argv[1] == 'True' else nullcontext()
with context as ownership:
    if ownership is not None:
        os.closerange(3, ownership.fileno())
        os.closerange(ownership.fileno() + 1, 256)
    print('ready', flush=True)
    sys.stdin.readline()
"""
    cli = [sys.executable, "-m", "app.db.test_database"]
    guard = subprocess.Popen(
        cli + ["run", "--", sys.executable, "-c", child, str(child_owns)],
        cwd=BACKEND_ROOT,
        env=environment,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    assert guard.stdout is not None
    try:
        assert select.select([guard.stdout], [], [], 10)[0], "child did not start"
        assert guard.stdout.readline().strip() == "ready"
        guard.kill()
        guard.wait(timeout=10)
        refused = subprocess.run(
            cli + ["reset"],
            cwd=BACKEND_ROOT,
            env=environment,
            capture_output=True,
            check=False,
            text=True,
            timeout=10,
        )
        assert refused.returncode == 2, refused.stderr
        assert "already has an active run" in refused.stderr
    finally:
        if guard.poll() is None:
            guard.terminate()
        guard.communicate(timeout=10)
        test_database.drop_disposable_databases(config, [config.target.database])
