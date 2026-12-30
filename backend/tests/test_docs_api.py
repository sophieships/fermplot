"""Tests for the documentation schema endpoints."""

from unittest.mock import MagicMock

import pytest
from sqlalchemy import Column, Integer, MetaData, Table, create_engine
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.pool import StaticPool

from app.api.endpoints import docs


def test_get_table_summary_quotes_table_identifiers(monkeypatch, http_request, principal_factory):
    table_name = "metrics; DROP TABLE runs--"
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    metadata = MetaData()
    Table(table_name, metadata, Column("id", Integer, primary_key=True))
    metadata.create_all(engine)

    monkeypatch.setattr(docs, "engine", engine)

    try:
        result = docs.get_table_summary(
            request=http_request("GET", "/api/docs/schema/tables"),
            actor=principal_factory(display_name="test"),
        )
    finally:
        engine.dispose()

    table_summaries = {table["name"]: table for table in result["tables"]}
    assert table_name in table_summaries
    assert table_summaries[table_name]["row_count"] == 0
    assert table_summaries[table_name]["column_count"] == 1


@pytest.mark.parametrize("path", ["/api/docs/schema", "/api/docs/schema/tables"])
def test_schema_database_error_returns_a_generic_500(
    path, monkeypatch, api_client, principal_factory
):
    failing_engine = MagicMock()
    failing_engine.connect.side_effect = ProgrammingError(
        "SELECT secret_column FROM private_table", {}, Exception("private_table is missing")
    )
    monkeypatch.setattr(docs, "engine", failing_engine)
    client = api_client(
        principal=principal_factory(platform_roles=["admin"]),
        raise_server_exceptions=False,
    )

    response = client.get(path)

    assert response.status_code == 500
    assert "private_table" not in response.text
    assert "secret_column" not in response.text


@pytest.mark.integration
@pytest.mark.parametrize("path", ["/api/docs/schema", "/api/docs/schema/tables"])
def test_schema_answers_a_coded_503_when_the_database_is_unreachable(
    path, monkeypatch, api_client, principal_factory
):
    unreachable = create_engine("postgresql+psycopg://nobody@127.0.0.1:1/absent")
    monkeypatch.setattr(docs, "engine", unreachable)
    client = api_client(principal=principal_factory(platform_roles=["admin"]), lifespan=False)

    response = client.get(path)

    assert response.status_code == 503
    assert response.json() == {
        "detail": {
            "code": "database_unavailable",
            "message": "Database temporarily unavailable",
        }
    }


@pytest.mark.integration
def test_schema_endpoints_describe_the_live_database(
    guarded_database, api_client, principal_factory
):
    client = api_client(principal=principal_factory(platform_roles=["admin"]), lifespan=False)

    schema = client.get("/api/docs/schema")
    summary = client.get("/api/docs/schema/tables")

    assert schema.status_code == 200, schema.text
    assert summary.status_code == 200, summary.text
    tables = schema.json()["tables"]
    assert tables["runs"]["columns"]["id"]["nullable"] is False
    assert {table["name"]: table["column_count"] for table in summary.json()["tables"]} == {
        name: len(table["columns"]) for name, table in tables.items()
    }
