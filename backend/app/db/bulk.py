"""Bounded bulk-insert helpers for generated and ingested data."""

from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, TypeVar, cast
from uuid import UUID

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb
from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Float,
    Integer,
    LargeBinary,
    Numeric,
    SmallInteger,
    String,
    Text,
    inspect,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TIMESTAMP
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import DeclarativeBase, Session
from sqlalchemy.sql.type_api import TypeEngine

ModelT = TypeVar("ModelT", bound=DeclarativeBase)

INSERT_BATCH_SIZE = 1_000


def _scalar_pg_type(column_type: TypeEngine[Any]) -> str | None:
    """Return the PostgreSQL binary COPY type name for a scalar SQLAlchemy type, or None."""
    if isinstance(column_type, PG_UUID):
        return "uuid"
    if isinstance(column_type, JSONB):
        return "jsonb"
    if isinstance(column_type, (TIMESTAMP, DateTime)):
        return "timestamptz" if column_type.timezone else "timestamp"
    if isinstance(column_type, SmallInteger):
        return "int2"
    if isinstance(column_type, BigInteger):
        return "int8"
    if isinstance(column_type, Integer):
        return "int4"
    if isinstance(column_type, Float):
        return "float8"
    if isinstance(column_type, Boolean):
        return "bool"
    if isinstance(column_type, Numeric):
        return "numeric"
    if isinstance(column_type, Text):
        return "text"
    if isinstance(column_type, String):
        return "varchar"
    if isinstance(column_type, Date):
        return "date"
    if isinstance(column_type, LargeBinary):
        return "bytea"
    return None


def _pg_copy_type(column_type: TypeEngine[Any]) -> str | None:
    """Return the PostgreSQL binary COPY type name for a column type, or None if unmapped."""
    if isinstance(column_type, ARRAY):
        item_type = _scalar_pg_type(column_type.item_type)
        return f"{item_type}[]" if item_type is not None else None
    return _scalar_pg_type(column_type)


def _as_utc(value: Any) -> Any:
    if isinstance(value, datetime) and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _adapt_binary_value(pg_type: str, value: Any) -> Any:
    """Coerce Python values that text COPY accepts loosely into binary-dumper types."""
    if value is None:
        return None
    if pg_type == "jsonb":
        return value if isinstance(value, Jsonb) else Jsonb(value)
    if pg_type == "uuid":
        return UUID(value) if isinstance(value, str) else value
    if pg_type == "uuid[]":
        return [UUID(item) if isinstance(item, str) else item for item in value]
    if pg_type == "timestamptz":
        return _as_utc(value)
    if pg_type == "timestamptz[]":
        return [_as_utc(item) for item in value]
    return value


def insert_models_in_batches(db: Session, rows: list[ModelT]) -> None:
    """Insert transient ORM rows with caller-assigned IDs, one ``COPY`` per column pattern.

    Uses PostgreSQL's binary ``COPY`` protocol whenever every column in a group maps to a
    known PostgreSQL wire type, avoiding per-element text formatting and parsing on array
    columns. A nullable ``None`` is left out of its row's column list: binding Python None
    to JSONB produces JSON ``null``, which the validation constraints reject as distinct
    from SQL NULL.
    """
    if not rows:
        return

    model = type(rows[0])
    mapper = inspect(model)
    table = mapper.local_table
    columns = list(table.columns)
    attributes = [mapper.get_property_by_column(column).key for column in columns]
    json_columns = {column.name for column in columns if isinstance(column.type, JSONB)}
    pg_types = {column.name: _pg_copy_type(column.type) for column in columns}

    grouped: dict[tuple[str, ...], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        values: dict[str, Any] = {}
        for column, attribute in zip(columns, attributes, strict=True):
            value = getattr(row, attribute)
            if value is not None or (not column.nullable and column.server_default is None):
                values[column.name] = value
        grouped[tuple(values)].append(values)

    # The session's own DBAPI connection, so the COPY joins the open transaction. psycopg 3
    # is the only installed driver, and a connection checked out by the session is never None.
    connection = cast(psycopg.Connection, db.connection().connection.dbapi_connection)
    quoted_table = (
        sql.Identifier(table.schema, table.name) if table.schema else sql.Identifier(table.name)
    )
    for names, mappings in grouped.items():
        column_list = sql.SQL(", ").join(sql.Identifier(name) for name in names)
        resolved = [pg_types[name] for name in names]
        use_binary = all(item is not None for item in resolved)
        if use_binary:
            binary_types = [cast(str, item) for item in resolved]
            statement = sql.SQL("COPY {} ({}) FROM STDIN (FORMAT BINARY)").format(
                quoted_table, column_list
            )
            with connection.cursor() as cursor, cursor.copy(statement) as copy:
                copy.set_types(binary_types)
                for offset in range(0, len(mappings), INSERT_BATCH_SIZE):
                    for mapping in mappings[offset : offset + INSERT_BATCH_SIZE]:
                        copy.write_row(
                            tuple(
                                _adapt_binary_value(pg_type, mapping[name])
                                for name, pg_type in zip(names, binary_types, strict=True)
                            )
                        )
        else:
            statement = sql.SQL("COPY {} ({}) FROM STDIN").format(quoted_table, column_list)
            with connection.cursor() as cursor, cursor.copy(statement) as copy:
                for offset in range(0, len(mappings), INSERT_BATCH_SIZE):
                    for mapping in mappings[offset : offset + INSERT_BATCH_SIZE]:
                        copy.write_row(
                            tuple(
                                Jsonb(mapping[name]) if name in json_columns else mapping[name]
                                for name in names
                            )
                        )
