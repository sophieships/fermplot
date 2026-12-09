"""Alembic environment configuration for backend database migrations."""

from __future__ import annotations

import os
import sys
from logging.config import fileConfig
from pathlib import Path

from alembic.script import ScriptDirectory
from sqlalchemy import inspect, pool, text

from alembic import context

# `import app...` must work when Alembic runs from the alembic/ directory.
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app.models.analysis_conventions  # noqa: E402,F401
import app.models.analysis_plans  # noqa: E402,F401
import app.models.domain  # noqa: E402,F401
import app.models.settings  # noqa: E402,F401
from app.db.engines import create_utc_engine  # noqa: E402
from app.models.base import Base  # noqa: E402

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

# Migration credentials first, so an application-role restriction is not read as
# a migration failure.
db_url = os.getenv("MIGRATION_DATABASE_URL") or os.getenv("DATABASE_URL")
if db_url is not None and db_url != "":
    config.set_main_option("sqlalchemy.url", db_url)

target_metadata = Base.metadata

# Hidden from `alembic check`: the audit partitions exist only in SQL, and
# idx_runs_workspace_seed's reflected CASE expression never matches its declaration.
_UNCOMPARABLE_INDEXES = frozenset({"idx_runs_workspace_seed"})


def _include_modeled_object(object_, name, type_, reflected, compare_to):
    """Exclude the objects autogenerate cannot compare (see above)."""
    table_name = getattr(getattr(object_, "table", None), "name", None)
    return not (
        (type_ == "table" and name.startswith("audit_logs"))
        or (table_name is not None and table_name.startswith("audit_logs"))
        or (type_ == "index" and name in _UNCOMPARABLE_INDEXES)
    )


def _reject_unknown_revision(connection) -> None:
    """Fail with a clear message when the database names a revision this checkout does not have.

    Alembic's own error for the case is a KeyError deep in the revision map.
    """
    if not inspect(connection).has_table("alembic_version"):
        return
    installed = set(connection.execute(text("SELECT version_num FROM alembic_version")).scalars())
    known = {revision.revision for revision in ScriptDirectory.from_config(config).walk_revisions()}
    unknown = installed - known
    if unknown:
        raise RuntimeError(
            f"Database is stamped with a revision this checkout does not know: "
            f"{sorted(unknown)}. History is append-only from the frozen baseline: "
            "check out a revision of the repository that includes it, or restore the "
            "database from a backup. A disposable local development database can be "
            "recreated with `make dev-db-rebuild`."
        )


def run_migrations_offline() -> None:
    """Run migrations in offline mode without creating an Engine."""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        include_object=_include_modeled_object,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in online mode using a live database connection."""
    url = config.get_main_option("sqlalchemy.url")
    if url is None or url == "":
        raise RuntimeError(
            "Alembic requires sqlalchemy.url, MIGRATION_DATABASE_URL or DATABASE_URL"
        )
    connectable = create_utc_engine(url, poolclass=pool.NullPool)

    with connectable.connect() as connection:
        _reject_unknown_revision(connection)
        connection.commit()
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            include_object=_include_modeled_object,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
