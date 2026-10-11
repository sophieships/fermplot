"""Documentation endpoints for the live database schema and Sphinx builds."""

import re
import subprocess
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import inspect, text
from sqlalchemy.exc import OperationalError, SQLAlchemyError

from app.core.auth import require_auth
from app.core.authorization import require_platform_admin
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import engine
from app.schemas.auth import Principal

router = APIRouter()

BACKEND_DIR = Path(__file__).resolve().parents[3]
SPHINX_SOURCE_DIR = BACKEND_DIR / "docs" / "sphinx"
SPHINX_BUILD_DIR = SPHINX_SOURCE_DIR / "_build" / "html"
SPHINX_DOCTREE_DIR = SPHINX_SOURCE_DIR / "_build" / "doctrees"
DOCS_BUILD_TIMEOUT_SECONDS = 60
DOCS_BUILD_OUTPUT_LIMIT = 4000
REDACTED_PATH = "[path]"
REDACTED_ENV_VALUE = "[redacted]"
ENV_ASSIGNMENT_PATTERN = re.compile(r"(?m)\b(export\s+)?([A-Z][A-Z0-9_]{1,63})=([^\s]+)")
ABSOLUTE_PATH_PATTERN = re.compile(r"(?<![A-Za-z0-9+.-])(?:/[A-Za-z0-9._-]+)+/?")


def _sanitize_build_output(output: str) -> str:
    """Redact sensitive paths and environment variable values from build output."""
    sanitized = output.strip()
    if not sanitized:
        return sanitized

    sanitized = ENV_ASSIGNMENT_PATTERN.sub(
        lambda match: f"{match.group(1) or ''}{match.group(2)}={REDACTED_ENV_VALUE}",
        sanitized,
    )

    known_paths = {
        str(BACKEND_DIR),
        str(SPHINX_SOURCE_DIR),
        str(SPHINX_BUILD_DIR),
        str(SPHINX_DOCTREE_DIR),
        str(Path.home()),
    }
    for path in sorted(known_paths, key=len, reverse=True):
        if path:
            sanitized = sanitized.replace(path, REDACTED_PATH)

    sanitized = ABSOLUTE_PATH_PATTERN.sub(REDACTED_PATH, sanitized)
    if len(sanitized) > DOCS_BUILD_OUTPUT_LIMIT:
        sanitized = f"{sanitized[:DOCS_BUILD_OUTPUT_LIMIT]}...[truncated]"

    return sanitized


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


@router.post(
    "/build",
    summary="Trigger documentation build",
    dependencies=[Depends(require_platform_admin)],
)
@limiter.limit(WRITE_LIMIT)
def build_documentation(
    request: Request,
    actor: Principal = Depends(require_auth),
):
    """Trigger a rebuild of the Sphinx documentation."""
    SPHINX_BUILD_DIR.mkdir(parents=True, exist_ok=True)
    SPHINX_DOCTREE_DIR.mkdir(parents=True, exist_ok=True)

    try:
        result = subprocess.run(
            [
                "sphinx-build",
                "-b",
                "html",
                "-d",
                str(SPHINX_DOCTREE_DIR),
                str(SPHINX_SOURCE_DIR),
                str(SPHINX_BUILD_DIR),
            ],
            cwd=SPHINX_SOURCE_DIR,
            capture_output=True,
            text=True,
            timeout=DOCS_BUILD_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        raise HTTPException(status_code=408, detail="Documentation build timed out")
    except FileNotFoundError:
        raise HTTPException(status_code=500, detail="Sphinx build command not available")
    except subprocess.SubprocessError:
        raise HTTPException(status_code=500, detail="Documentation build process failed")
    except OSError:
        raise HTTPException(
            status_code=500,
            detail="Documentation build failed due to file system error",
        )

    if result.returncode != 0:
        error_output = _sanitize_build_output(
            "\n".join(part for part in (result.stderr, result.stdout) if part and part.strip())
        )
        return {
            "status": "error",
            "message": "Documentation build failed",
            "error": error_output,
        }

    return {
        "status": "success",
        "message": "Documentation built successfully",
        "output": _sanitize_build_output(result.stdout),
    }
