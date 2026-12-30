"""Documentation endpoints for the live database schema."""

from typing import TypedDict, cast

from fastapi import APIRouter, Depends, Request
from sqlalchemy import inspect, text
from sqlalchemy.exc import OperationalError

from app.api.refusals import TEXT, coded_refusal, refusal_responses
from app.auth import require_auth, require_platform_admin
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import engine
from app.kernel.refusals import Refusal, RefusalKind
from app.schemas.auth import Principal

router = APIRouter()

_DATABASE_UNAVAILABLE = refusal_responses(
    503,
    "The database could not be reached",
    coded_refusal("database_unavailable", message=TEXT),
)


class _DatabaseUnavailable(Refusal):
    def __init__(self) -> None:
        super().__init__(
            RefusalKind.UNAVAILABLE,
            "database_unavailable",
            message="Database temporarily unavailable",
        )


_SchemaColumn = TypedDict(
    "_SchemaColumn",
    {"type": str, "nullable": bool, "primary_key": bool, "default": str | None},
)
_SchemaIndex = TypedDict(
    "_SchemaIndex",
    {"name": str | None, "columns": list[str | None], "unique": bool},
)
_SchemaForeignKey = TypedDict(
    "_SchemaForeignKey",
    {"constrained_columns": list[str], "referred_table": str, "referred_columns": list[str]},
)
_SchemaTable = TypedDict(
    "_SchemaTable",
    {
        "columns": dict[str, _SchemaColumn],
        "indexes": list[_SchemaIndex],
        "foreign_keys": list[_SchemaForeignKey],
    },
)
_SchemaRelationship = TypedDict(
    "_SchemaRelationship",
    {"from_table": str, "from_columns": list[str], "to_table": str, "to_columns": list[str]},
)
_SchemaMetadata = TypedDict("_SchemaMetadata", {"database_type": str, "schema_version": str})
_DatabaseSchema = TypedDict(
    "_DatabaseSchema",
    {
        "tables": dict[str, _SchemaTable],
        "relationships": list[_SchemaRelationship],
        "metadata": _SchemaMetadata,
    },
)
_TableSummary = TypedDict("_TableSummary", {"name": str, "row_count": int, "column_count": int})
_TableSummaries = TypedDict("_TableSummaries", {"tables": list[_TableSummary]})


@router.get(
    "/schema",
    response_model=None,
    responses=_DATABASE_UNAVAILABLE,
    summary="Get live database schema information",
    dependencies=[Depends(require_platform_admin)],
)
@limiter.limit(DATA_LIMIT)
def get_database_schema(
    request: Request,
    actor: Principal = Depends(require_auth),
) -> _DatabaseSchema:
    """Return live database schema including tables, columns, and relationships."""
    try:
        with engine.connect() as conn:
            inspector = inspect(conn)
            schema_info: _DatabaseSchema = {
                "tables": {},
                "relationships": [],
                "metadata": {
                    "database_type": "PostgreSQL",
                    "schema_version": "2.0 (minimal core schema)",
                },
            }

            for table_name in inspector.get_table_names():
                table_info: _SchemaTable = {"columns": {}, "indexes": [], "foreign_keys": []}

                for column in inspector.get_columns(table_name):
                    table_info["columns"][column["name"]] = {
                        "type": str(column["type"]),
                        "nullable": column["nullable"],
                        "primary_key": cast(bool, column.get("primary_key", False)),
                        "default": column.get("default"),
                    }

                for index in inspector.get_indexes(table_name):
                    table_info["indexes"].append(
                        {
                            "name": index["name"],
                            "columns": index["column_names"],
                            "unique": index["unique"],
                        }
                    )

                for fk in inspector.get_foreign_keys(table_name):
                    table_info["foreign_keys"].append(
                        {
                            "constrained_columns": fk["constrained_columns"],
                            "referred_table": fk["referred_table"],
                            "referred_columns": fk["referred_columns"],
                        }
                    )
                    schema_info["relationships"].append(
                        {
                            "from_table": table_name,
                            "from_columns": fk["constrained_columns"],
                            "to_table": fk["referred_table"],
                            "to_columns": fk["referred_columns"],
                        }
                    )

                schema_info["tables"][table_name] = table_info

        return schema_info

    except OperationalError as exc:
        raise _DatabaseUnavailable from exc


@router.get(
    "/schema/tables",
    response_model=None,
    responses=_DATABASE_UNAVAILABLE,
    summary="Get table list with row counts",
    dependencies=[Depends(require_platform_admin)],
)
@limiter.limit(DATA_LIMIT)
def get_table_summary(
    request: Request,
    actor: Principal = Depends(require_auth),
) -> _TableSummaries:
    """Return summary of all tables with row counts and column counts."""
    try:
        with engine.connect() as conn:
            inspector = inspect(conn)
            tables: list[_TableSummary] = []
            identifier_preparer = engine.dialect.identifier_preparer

            for table_name in inspector.get_table_names():
                quoted_table_name = identifier_preparer.quote(table_name)
                result = conn.execute(text(f"SELECT COUNT(*) FROM {quoted_table_name}"))
                row_count = result.scalar_one()

                tables.append(
                    {
                        "name": table_name,
                        "row_count": row_count,
                        "column_count": len(inspector.get_columns(table_name)),
                    }
                )

        return {"tables": tables}

    except OperationalError as exc:
        raise _DatabaseUnavailable from exc
