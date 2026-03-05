"""Documentation endpoints for serving generated database schema docs."""

import subprocess
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from sqlalchemy import inspect, text
from sqlalchemy.exc import OperationalError, SQLAlchemyError

from app.core.auth import require_auth
from app.core.rate_limit import WRITE_LIMIT, limiter
from app.db.database import engine

router = APIRouter()

SPHINX_BUILD_DIR = (
    Path(__file__).parent.parent.parent.parent / "docs" / "sphinx" / "_build" / "html"
)


@router.get("/schema", summary="Get live database schema information")
async def get_database_schema():
    """Return live database schema including tables, columns, and relationships."""
    try:
        inspector = inspect(engine)
        schema_info = {
            "tables": {},
            "relationships": [],
            "metadata": {
                "database_type": "PostgreSQL",
                "schema_version": "2.0 (minimal core schema)"
            }
        }

        for table_name in inspector.get_table_names():
            table_info = {
                "columns": {},
                "indexes": [],
                "foreign_keys": []
            }

            for column in inspector.get_columns(table_name):
                table_info["columns"][column["name"]] = {
                    "type": str(column["type"]),
                    "nullable": column["nullable"],
                    "primary_key": column.get("primary_key", False),
                    "default": str(column.get("default")) if column.get("default") else None
                }

            for index in inspector.get_indexes(table_name):
                table_info["indexes"].append({
                    "name": index["name"],
                    "columns": index["column_names"],
                    "unique": index["unique"]
                })

            for fk in inspector.get_foreign_keys(table_name):
                table_info["foreign_keys"].append({
                    "constrained_columns": fk["constrained_columns"],
                    "referred_table": fk["referred_table"],
                    "referred_columns": fk["referred_columns"]
                })
                schema_info["relationships"].append({
                    "from_table": table_name,
                    "from_columns": fk["constrained_columns"],
                    "to_table": fk["referred_table"],
                    "to_columns": fk["referred_columns"]
                })

            schema_info["tables"][table_name] = table_info

        return schema_info

    except OperationalError:
        raise HTTPException(status_code=503, detail="Database temporarily unavailable")
    except SQLAlchemyError as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


@router.get("/schema/tables", summary="Get table list with row counts")
async def get_table_summary():
    """Return summary of all tables with row counts and column counts."""
    try:
        inspector = inspect(engine)
        tables = []
        identifier_preparer = engine.dialect.identifier_preparer

        for table_name in inspector.get_table_names():
            quoted_table_name = identifier_preparer.quote(table_name)
            with engine.connect() as conn:
                result = conn.execute(text(f"SELECT COUNT(*) FROM {quoted_table_name}"))
                row_count = result.scalar()

            tables.append({
                "name": table_name,
                "row_count": row_count,
                "column_count": len(inspector.get_columns(table_name))
            })

        return {"tables": tables}

    except OperationalError:
        raise HTTPException(status_code=503, detail="Database temporarily unavailable")
    except SQLAlchemyError as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


@router.get("/database", response_class=HTMLResponse, summary="Serve database documentation")
@router.get("/database/", response_class=HTMLResponse, summary="Serve database documentation")
async def get_database_docs():
    """Serve generated Sphinx HTML documentation for the database schema."""
    index_file = SPHINX_BUILD_DIR / "index.html"

    if not index_file.exists():
        return HTMLResponse("""
        <html>
        <head><title>Database Documentation - Not Built</title></head>
        <body style="font-family: Arial, sans-serif; margin: 40px;">
            <h1>Database Documentation</h1>
            <p><strong>Documentation not yet built.</strong></p>
            <p>To build the database documentation:</p>
            <pre style="background: #f5f5f5; padding: 15px; border-radius: 5px;">
cd backend/docs/sphinx
make html
            </pre>
            <p>Then refresh this page to view the generated documentation.</p>
            <hr>
            <p><a href="/api/docs/schema">View live schema API →</a></p>
        </body>
        </html>
        """)

    with open(index_file, 'r', encoding='utf-8') as f:
        content = f.read()
        content = content.replace('href="database/', 'href="/api/docs/database/database/')
        content = content.replace('src="_static/', 'src="/api/docs/database/_static/')

    return HTMLResponse(content)


@router.get("/database/{path:path}", summary="Serve database documentation assets")
async def get_database_docs_assets(path: str):
    """Serve static assets for database documentation."""
    file_path = SPHINX_BUILD_DIR / path

    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(status_code=404, detail="Documentation file not found")

    return FileResponse(file_path)


@router.post("/build", summary="Trigger documentation build")
@limiter.limit(WRITE_LIMIT)
async def build_documentation(
    request: Request,
    actor: str = Depends(require_auth),
):
    """Trigger a rebuild of the Sphinx documentation."""
    sphinx_dir = Path(__file__).parent.parent.parent.parent / "docs" / "sphinx"

    try:
        result = subprocess.run(
            ["make", "html"],
            cwd=sphinx_dir,
            capture_output=True,
            text=True,
            timeout=60
        )
    except subprocess.TimeoutExpired:
        raise HTTPException(status_code=408, detail="Documentation build timed out")
    except FileNotFoundError:
        raise HTTPException(status_code=500, detail="Sphinx not found - ensure sphinx is installed")
    except subprocess.SubprocessError as e:
        raise HTTPException(status_code=500, detail=f"Documentation build failed: {str(e)}")
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"File system error: {e.strerror}")

    if result.returncode != 0:
        return {
            "status": "error",
            "message": "Documentation build failed",
            "error": result.stderr
        }

    return {
        "status": "success",
        "message": "Documentation built successfully",
        "output": result.stdout
    }
