"""Bounded bulk-insert helpers for generated and ingested data."""

from collections import defaultdict
from typing import Any, TypeVar

from sqlalchemy import insert, inspect
from sqlalchemy.orm import DeclarativeBase, Session

ModelT = TypeVar("ModelT", bound=DeclarativeBase)

# Keep well below PostgreSQL's bind-parameter ceiling even for the widest rows.
INSERT_BATCH_SIZE = 1_000


def insert_models_in_batches(db: Session, rows: list[ModelT]) -> None:
    """Insert transient ORM rows using bounded Core executions.

    Callers assign IDs before insertion so related batches retain exact lineage
    without per-row ``RETURNING`` round trips. Core inserts still execute every
    database constraint, trigger, and transaction rollback used by ORM inserts.
    """
    if not rows:
        return

    model = type(rows[0])
    mapper = inspect(model)
    table = mapper.local_table
    grouped_mappings: dict[tuple[str, ...], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        values: dict[str, Any] = {}
        for column in table.columns:
            attribute = mapper.get_property_by_column(column).key
            value = getattr(row, attribute)
            # Omitting nullable None values produces SQL NULL. Binding Python
            # None to JSONB would instead produce JSON `null`, which validation
            # constraints deliberately distinguish from SQL NULL.
            if value is not None or (not column.nullable and column.server_default is None):
                values[column.name] = value
        grouped_mappings[tuple(values)].append(values)

    for mappings in grouped_mappings.values():
        for offset in range(0, len(mappings), INSERT_BATCH_SIZE):
            db.execute(insert(table), mappings[offset : offset + INSERT_BATCH_SIZE])
