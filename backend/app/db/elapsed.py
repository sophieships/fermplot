from datetime import datetime

from sqlalchemy import ColumnElement, Float, SQLColumnExpression, func, type_coerce


def elapsed_hours_sql(
    instant: SQLColumnExpression[datetime | None],
    origin: datetime,
) -> ColumnElement[float | None]:
    """Build the PostgreSQL expression for the hours from ``origin`` to ``instant``."""
    return type_coerce(func.extract("epoch", instant - origin) / 3600.0, Float)
