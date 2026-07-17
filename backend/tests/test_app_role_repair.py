"""Application-role repair tests for Docker startup."""

from __future__ import annotations

from app.db import app_role


class _FakeCursor:
    def __init__(self, *, role_exists: bool, audit_tables: list[str]):
        self._role_exists = role_exists
        self._audit_tables = audit_tables
        self.statements = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, statement, params=None):
        self.statements.append((statement, params))

    def fetchone(self):
        return (1,) if self._role_exists else None

    def fetchall(self):
        return [(table_name,) for table_name in self._audit_tables]


class _FakeConnection:
    def __init__(self, cursor: _FakeCursor):
        self.cursor_instance = cursor

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def cursor(self):
        return self.cursor_instance


def test_to_psycopg_dsn_strips_sqlalchemy_driver() -> None:
    assert (
        app_role._to_psycopg_dsn("postgresql+psycopg://fermplot:pw@db:5432/fermplot")
        == "postgresql://fermplot:pw@db:5432/fermplot"
    )


def test_parse_role_config_decodes_dsn_fields() -> None:
    config = app_role._parse_role_config(
        "postgresql+psycopg://fermplot_app:p%40ss@db:5432/fermplot",
        "postgresql+psycopg://fermplot:owner@db:5432/fermplot",
    )

    assert config.role_name == "fermplot_app"
    assert config.role_password == "p@ss"
    assert config.database_name == "fermplot"
    assert config.owner_role_name == "fermplot"


def test_ensure_app_role_skips_owner_role(monkeypatch) -> None:
    def fail_connect(*args, **kwargs):
        raise AssertionError("role repair should not connect when app role is owner role")

    monkeypatch.setattr(app_role.psycopg, "connect", fail_connect)

    result = app_role.ensure_app_role(
        app_dsn="postgresql+psycopg://fermplot:fermplot@db:5432/fermplot",
        migration_dsn="postgresql+psycopg://fermplot:fermplot@db:5432/fermplot",
    )

    assert result.skipped is True
    assert result.reason == "application DSN uses the owner role"


def test_ensure_app_role_repairs_password_and_audit_grants(monkeypatch) -> None:
    cursor = _FakeCursor(role_exists=True, audit_tables=["audit_logs", "audit_logs_2026_07"])
    connection = _FakeConnection(cursor)
    connect_calls = []

    def fake_connect(dsn, *, autocommit):
        connect_calls.append((dsn, autocommit))
        return connection

    monkeypatch.setattr(app_role.psycopg, "connect", fake_connect)

    result = app_role.ensure_app_role(
        app_dsn="postgresql+psycopg://fermplot_app:fermplot_app@db:5432/fermplot",
        migration_dsn="postgresql+psycopg://fermplot:fermplot@db:5432/fermplot",
    )

    assert result.skipped is False
    assert connect_calls == [("postgresql://fermplot:fermplot@db:5432/fermplot", True)]
    rendered_statements = [
        statement if isinstance(statement, str) else repr(statement)
        for statement, _params in cursor.statements
    ]
    assert any("ALTER ROLE" in statement for statement in rendered_statements)
    assert any(
        "GRANT SELECT, INSERT, UPDATE, DELETE" in statement
        for statement in rendered_statements
    )
    assert any(
        "GRANT SELECT, INSERT ON TABLES" in statement
        for statement in rendered_statements
    )
    assert not any(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES" in statement
        for statement in rendered_statements
    )
    assert any(
        "GRANT USAGE, SELECT ON SEQUENCES" in statement for statement in rendered_statements
    )
    assert not any("UPDATE ON SEQUENCES" in statement for statement in rendered_statements)
    assert any("REVOKE UPDATE, DELETE" in statement for statement in rendered_statements)
