"""Tests for the guarded local development database rebuild."""

from __future__ import annotations

import os
import sys
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool

from app.db import development_database
from app.db.development_database import (
    DevelopmentDatabaseConfig,
    DevelopmentDatabaseSafetyError,
    DevelopmentDatabaseTarget,
    rebuild_development_database,
    refuse_pinned_development_database,
    reset_development_database,
    validate_development_database_environment,
)
from app.services import retained_storage
from app.services.retained_storage import RetainedStorageError, retained_file_exclusion

APP_URL = "postgresql+psycopg://fermplot_app:app@localhost:5532/fermplot"
OWNER_URL = "postgresql+psycopg://fermplot:owner@localhost:5532/fermplot"


def _environment(**overrides: str) -> dict[str, str]:
    return {
        "ENV": "development",
        "DATABASE_URL": APP_URL,
        "MIGRATION_DATABASE_URL": OWNER_URL,
        **overrides,
    }


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"ENV": "production"}, "ENV must be exactly"),
        ({"DATABASE_URL": ""}, "DATABASE_URL is required"),
        ({"MIGRATION_DATABASE_URL": ""}, "MIGRATION_DATABASE_URL is required"),
        ({"DATABASE_URL": "sqlite:///fermplot"}, "PostgreSQL"),
        (
            {"DATABASE_URL": APP_URL.replace("localhost", "database.example")},
            "same host",
        ),
        (
            {
                "DATABASE_URL": f"{APP_URL}_other",
                "MIGRATION_DATABASE_URL": f"{OWNER_URL}_other",
            },
            "name 'fermplot_other' is not allowed",
        ),
        (
            {"DATABASE_URL": f"{APP_URL}?hostaddr=203.0.113.10"},
            "cannot route",
        ),
        ({"DEV_DATA_PROFILE": "full"}, "must be one of"),
        ({"UPLOAD_STORAGE_DIR": "/tmp/uploads"}, "not a known local"),
    ],
)
def test_refuses_unsafe_configuration_without_connecting(
    monkeypatch,
    overrides,
    message,
):
    monkeypatch.setattr(
        "psycopg.connect",
        lambda *args, **kwargs: pytest.fail("validation opened a socket"),
    )

    with pytest.raises(DevelopmentDatabaseSafetyError, match=message):
        validate_development_database_environment(_environment(**overrides))


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "::1", "db"])
def test_accepts_known_local_hosts_and_defaults_to_minimal(host):
    app_url = APP_URL.replace("localhost", f"[{host}]" if ":" in host else host)
    owner_url = OWNER_URL.replace("localhost", f"[{host}]" if ":" in host else host)

    config, profile = validate_development_database_environment(
        _environment(DATABASE_URL=app_url, MIGRATION_DATABASE_URL=owner_url)
    )

    assert config.target.host == host
    assert profile == "minimal"


@pytest.mark.parametrize("profile", ["none", "minimal", "demo", "scale"])
def test_accepts_every_development_data_profile(profile):
    _, actual = validate_development_database_environment(
        _environment(DEV_DATA_PROFILE=profile)
    )

    assert actual == profile


def test_reset_scrubs_routing_and_structurally_quotes_targets(monkeypatch):
    config, _ = validate_development_database_environment(_environment())
    executions = []
    observed_hostaddr = []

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

    disposed = []
    loaded = SimpleNamespace(engine=SimpleNamespace(dispose=lambda: disposed.append(True)))
    targets = []

    def connect(dsn, *args, **kwargs):
        observed_hostaddr.append(os.getenv("PGHOSTADDR"))
        targets.append((dsn, list(disposed)))
        return Connection()

    monkeypatch.setenv("PGHOSTADDR", "203.0.113.10")
    monkeypatch.setitem(sys.modules, "app.db.database", loaded)
    monkeypatch.setattr("psycopg.connect", connect)

    reset_development_database(config)

    assert targets == [("postgresql://fermplot:owner@localhost:5532/postgres", [True])]
    assert observed_hostaddr == [None]
    assert os.environ["PGHOSTADDR"] == "203.0.113.10"
    assert executions[0][1] == ("fermplot",)
    assert all(not isinstance(statement, str) for statement, _ in executions[1:])


def test_child_environment_removes_ambient_routing_aliases():
    config, _ = validate_development_database_environment(_environment())

    child = config.child_environment(
        {
            "PGHOSTADDR": "203.0.113.10",
            "DATABASE_URL": "postgresql://prod/prod",
            "MIGRATION_DATABASE_URL": "postgresql://prod/prod",
        }
    )

    assert "PGHOSTADDR" not in child
    assert child["DATABASE_URL"] == APP_URL
    assert child["MIGRATION_DATABASE_URL"] == OWNER_URL


def _config(upload_path):
    return DevelopmentDatabaseConfig(
        database_url=APP_URL,
        migration_database_url=OWNER_URL,
        target=DevelopmentDatabaseTarget("localhost", 5532, "fermplot", "fermplot"),
        upload_path=upload_path,
    )


def test_rebuild_inspects_evidence_before_drop_under_volume_exclusion_released_for_loaders(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(retained_storage, "LOCK_WAIT_SECONDS", 0.015)
    upload_path = tmp_path / "uploads"
    steps = []

    def while_excluded(name):
        def step(*args, **kwargs):
            with pytest.raises(RetainedStorageError, match="busy"):
                with retained_file_exclusion(upload_path):
                    pytest.fail(f"{name} must run under the whole-volume exclusion")
            steps.append(name)

        return step

    def child(command, environment):
        with retained_file_exclusion(upload_path):
            steps.append(("run", command[2]))

    monkeypatch.setattr(
        development_database, "refuse_pinned_development_database", while_excluded("preflight")
    )
    monkeypatch.setattr(
        development_database, "reset_development_database", while_excluded("drop")
    )
    monkeypatch.setattr(development_database, "_clear_uploads", while_excluded("clear"))
    monkeypatch.setattr(development_database, "_run", child)

    rebuild_development_database(
        _config(upload_path), "none", environ={"UPLOAD_STORAGE_DIR": str(upload_path)}
    )

    assert steps[:3] == ["preflight", "drop", "clear"]
    assert steps[3] == ("run", "alembic")
    assert upload_path.is_dir()


def test_rebuild_empties_the_validated_upload_directory(tmp_path, monkeypatch):
    upload_path = tmp_path / "uploads"
    (upload_path / "workspace" / "nested").mkdir(parents=True)
    (upload_path / "workspace" / "nested" / "run.csv").write_text("t,od\n")
    (upload_path / "stray.csv").write_text("t,od\n")
    outside = tmp_path / "outside"
    outside.mkdir()
    (upload_path / "link").symlink_to(outside)
    monkeypatch.setattr(development_database, "refuse_pinned_development_database", lambda *a: None)
    monkeypatch.setattr(development_database, "reset_development_database", lambda config: None)
    monkeypatch.setattr(development_database, "_run", lambda *args: None)

    rebuild_development_database(
        _config(upload_path), "none", environ={"UPLOAD_STORAGE_DIR": str(upload_path)}
    )

    assert list(upload_path.iterdir()) == []
    assert outside.is_dir()


def test_pinned_evidence_stops_the_rebuild_before_the_drop(tmp_path, monkeypatch):
    def refuse(config, upload_root):
        raise RetainedStorageError("retained_evidence_pinned")

    monkeypatch.setattr(development_database, "refuse_pinned_development_database", refuse)
    monkeypatch.setattr(
        development_database,
        "reset_development_database",
        lambda config: pytest.fail("dropped a database that pins retained evidence"),
    )
    monkeypatch.setattr(development_database, "_run", lambda *args: pytest.fail("ran children"))
    monkeypatch.setattr(development_database, "DEFAULT_UPLOAD_STORAGE_DIR", tmp_path / "default")

    for upload_path in (tmp_path / "uploads", None):
        environ = {} if upload_path is None else {"UPLOAD_STORAGE_DIR": str(upload_path)}
        with pytest.raises(RetainedStorageError, match="evidence_pinned"):
            rebuild_development_database(_config(upload_path), "none", environ=environ)


def test_unspecified_storage_fences_the_default_root_but_is_never_cleared(tmp_path, monkeypatch):
    monkeypatch.setattr(retained_storage, "LOCK_WAIT_SECONDS", 0.015)
    default_root = tmp_path / "default-uploads"
    (default_root / "kept").mkdir(parents=True)
    monkeypatch.setattr(development_database, "DEFAULT_UPLOAD_STORAGE_DIR", default_root)
    steps = []

    def while_excluded(name):
        def step(*args, **kwargs):
            with pytest.raises(RetainedStorageError, match="busy"):
                with retained_file_exclusion(default_root):
                    pytest.fail(f"{name} must run under the default root's exclusion")
            steps.append((name, args))

        return step

    monkeypatch.setattr(
        development_database, "refuse_pinned_development_database", while_excluded("preflight")
    )
    monkeypatch.setattr(development_database, "reset_development_database", while_excluded("drop"))
    monkeypatch.setattr(development_database, "_run", lambda *args: steps.append("run"))

    rebuild_development_database(_config(None), "none", environ={})

    assert [step[0] for step in steps[:2]] == ["preflight", "drop"]
    assert steps[0][1] == (_config(None), default_root)
    assert (default_root / "kept").is_dir()


def test_child_environment_storage_must_match_the_validated_configuration(tmp_path, monkeypatch):
    monkeypatch.setattr(
        development_database,
        "refuse_pinned_development_database",
        lambda *args: pytest.fail("fenced the wrong root"),
    )

    with pytest.raises(DevelopmentDatabaseSafetyError, match="differs"):
        rebuild_development_database(
            _config(None), "none", environ={"UPLOAD_STORAGE_DIR": str(tmp_path / "elsewhere")}
        )


RETAINED_TABLES = {"alembic_version", "scientific_input_manifests", "retained_storage_capacity"}


@pytest.mark.parametrize(
    ("tables", "versions", "measured_device", "expectation"),
    [
        (set(), [], None, "proceeds"),
        ({"alembic_version"}, ["upload_destination_20260905_01"], None, "proceeds"),
        ({"alembic_version"}, ["retained_inputs_20260905_01"], None, "refusing to drop"),
        ({"alembic_version"}, ["not_a_known_revision"], None, "refusing to drop"),
        (RETAINED_TABLES, [], None, "inspects"),
        (RETAINED_TABLES, [], "same", "inspects"),
        (RETAINED_TABLES, [], "other", "another volume"),
    ],
)
def test_preflight_trusts_only_the_retained_schema_on_the_measured_volume(
    monkeypatch, tmp_path, tables, versions, measured_device, expectation
):
    engine = create_engine("sqlite://", poolclass=StaticPool)
    columns = {
        "alembic_version": "version_num TEXT",
        "scientific_input_manifests": "id TEXT",
        "retained_storage_capacity": "id INTEGER, volume_device INTEGER",
    }
    with engine.begin() as connection:
        for table in tables:
            connection.execute(text(f"CREATE TABLE {table} ({columns[table]})"))
        for version in versions:
            connection.execute(text("INSERT INTO alembic_version VALUES (:v)"), {"v": version})
        if measured_device is not None:
            device = tmp_path.stat().st_dev if measured_device == "same" else -1
            connection.execute(
                text("INSERT INTO retained_storage_capacity VALUES (1, :d)"), {"d": device}
            )
    inspected = []
    monkeypatch.setattr(development_database, "_target_database_exists", lambda config: True)
    monkeypatch.setattr(development_database, "create_engine", lambda url: engine)
    monkeypatch.setattr(
        development_database, "assert_no_retained_evidence", lambda db: inspected.append(db)
    )

    if expectation in ("proceeds", "inspects"):
        refuse_pinned_development_database(_config(None), tmp_path)
    else:
        with pytest.raises(DevelopmentDatabaseSafetyError, match=expectation):
            refuse_pinned_development_database(_config(None), tmp_path)
    assert len(inspected) == (1 if expectation == "inspects" else 0)


def test_preflight_has_nothing_to_inspect_when_the_database_is_absent(monkeypatch, tmp_path):
    monkeypatch.setattr(development_database, "_target_database_exists", lambda config: False)
    monkeypatch.setattr(
        development_database, "create_engine", lambda url: pytest.fail("connected to nothing")
    )

    refuse_pinned_development_database(_config(None), tmp_path)
