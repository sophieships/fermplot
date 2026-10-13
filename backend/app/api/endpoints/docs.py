"""Documentation endpoints for the live database schema."""

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import inspect, text
from sqlalchemy.exc import OperationalError, SQLAlchemyError

from app.core.auth import require_auth
from app.core.authorization import require_platform_admin
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import engine
from app.schemas.auth import Principal

router = APIRouter()


@router.get(
    "/schema",
    summary="Get live database schema information",
    dependencies=[Depends(require_platform_admin)],
)
@limiter.limit(DATA_LIMIT)
def get_database_schema(
    request: Request,
    actor: Principal = Depends(require_auth),
):
    """Return live database schema including tables, columns, and relationships."""
    try:
        with engine.connect() as conn:
            inspector = inspect(conn)
            schema_info = {
                "tables": {},
                "relationships": [],
                "metadata": {
                    "database_type": "PostgreSQL",
                    "schema_version": "2.0 (minimal core schema)",
                },
            }

            for table_name in inspector.get_table_names():
                table_info = {"columns": {}, "indexes": [], "foreign_keys": []}

                for column in inspector.get_columns(table_name):
                    table_info["columns"][column["name"]] = {
                        "type": str(column["type"]),
                        "nullable": column["nullable"],
                        "primary_key": column.get("primary_key", False),
                        "default": str(column.get("default")) if column.get("default") else None,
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

    except OperationalError:
        raise HTTPException(status_code=503, detail="Database temporarily unavailable")
    except SQLAlchemyError as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


@router.get(
    "/schema/tables",
    summary="Get table list with row counts",
    dependencies=[Depends(require_platform_admin)],
)
@limiter.limit(DATA_LIMIT)
def get_table_summary(
    request: Request,
    actor: Principal = Depends(require_auth),
):
    """Return summary of all tables with row counts and column counts."""
    try:
        with engine.connect() as conn:
            inspector = inspect(conn)
            tables = []
            identifier_preparer = engine.dialect.identifier_preparer

            for table_name in inspector.get_table_names():
                quoted_table_name = identifier_preparer.quote(table_name)
                result = conn.execute(text(f"SELECT COUNT(*) FROM {quoted_table_name}"))
                row_count = result.scalar()

                tables.append(
                    {
                        "name": table_name,
                        "row_count": row_count,
                        "column_count": len(inspector.get_columns(table_name)),
                    }
                )

        return {"tables": tables}

    except OperationalError:
        raise HTTPException(status_code=503, detail="Database temporarily unavailable")
    except SQLAlchemyError as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")
