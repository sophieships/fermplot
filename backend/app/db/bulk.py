"""Bounded bulk-insert helpers for generated and ingested data."""

from collections import defaultdict
from typing import Any, TypeVar

from psycopg import Connection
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

    # The session's own DBAPI connection, so the COPY joins the open transaction.
    connection = db.connection().connection.driver_connection
    if not isinstance(connection, Connection):
        raise TypeError("Bulk inserts require a psycopg connection")
    quoted_table = f'"{table.schema}"."{table.name}"' if table.schema else f'"{table.name}"'
    for names, mappings in grouped.items():
        column_list = ", ".join(f'"{name}"' for name in names)
        statement = f"COPY {quoted_table} ({column_list}) FROM STDIN"
        with connection.cursor() as cursor, cursor.copy(statement) as copy:
            for offset in range(0, len(mappings), INSERT_BATCH_SIZE):
                for mapping in mappings[offset : offset + INSERT_BATCH_SIZE]:
                    copy.write_row(
                        tuple(
                            Jsonb(mapping[name]) if name in json_columns else mapping[name]
                            for name in names
                        )
                    )
