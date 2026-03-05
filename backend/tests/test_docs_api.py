"""Tests for documentation endpoints."""

import pytest
from sqlalchemy import Column, Integer, MetaData, Table, create_engine

from app.api.endpoints import docs


@pytest.mark.asyncio
async def test_get_table_summary_quotes_table_identifiers(monkeypatch):
    """Should safely query row counts for table names requiring quoting."""
    table_name = "metrics; DROP TABLE runs--"
    engine = create_engine("sqlite+pysqlite:///:memory:")
    metadata = MetaData()
    Table(table_name, metadata, Column("id", Integer, primary_key=True))
    metadata.create_all(engine)

    monkeypatch.setattr(docs, "engine", engine)

    result = await docs.get_table_summary()

    table_summaries = {table["name"]: table for table in result["tables"]}
    assert table_name in table_summaries
    assert table_summaries[table_name]["row_count"] == 0
    assert table_summaries[table_name]["column_count"] == 1
