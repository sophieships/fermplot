"""Bounded bulk-insert helpers for generated and ingested data."""

from collections import defaultdict
from typing import Any, TypeVar, cast

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb
from sqlalchemy import inspect
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Session

ModelT = TypeVar("ModelT", bound=DeclarativeBase)

INSERT_BATCH_SIZE = 1_000


def insert_models_in_batches(db: Session, rows: list[ModelT]) -> None:
    """Insert transient ORM rows with caller-assigned IDs, one ``COPY`` per column pattern.

    A nullable ``None`` is left out of its row's column list: binding Python None
    to JSONB produces JSON ``null``, which the validation constraints reject as
    distinct from SQL NULL.
    """
    if not rows:
        return

    model = type(rows[0])
    mapper = inspect(model)
    table = mapper.local_table
    columns = list(table.columns)
    attributes = [mapper.get_property_by_column(column).key for column in columns]
    json_columns = {column.name for column in columns if isinstance(column.type, JSONB)}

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
