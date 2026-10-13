"""Tests for the documentation schema endpoints."""

from sqlalchemy import Column, Integer, MetaData, Table, create_engine
from sqlalchemy.pool import StaticPool

from app.api.endpoints import docs


def test_get_table_summary_quotes_table_identifiers(
    monkeypatch, http_request, principal_factory
):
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
