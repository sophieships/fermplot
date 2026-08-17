"""Pin the rolling schema baseline contents to its Alembic revision ID.

The pre-user policy requires every schema change to bump the single baseline
revision. Nothing in Alembic enforces that: a database built at the current
revision from older models upgrades as a no-op and only fails at runtime. This
module computes a deterministic fingerprint of everything the baseline creates
(model DDL plus the canonical PostgreSQL SQL assets) so a unit test can fail
loudly the moment the schema changes without a revision bump.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable

from app.models.base import Base
import app.models.domain  # noqa: F401
import app.models.settings  # noqa: F401

_RESOURCE_ROOT = Path(__file__).resolve().parent
_BACKEND_ROOT = _RESOURCE_ROOT.parents[2]
PIN_PATH = _RESOURCE_ROOT / "FINGERPRINT"
_SQL_RESOURCES = (
    "functions.sql",
    "audit_schema.sql",
    "column_list_foreign_keys.sql",
    "triggers.sql",
    "structural_seed.sql",
)


def render_schema_source() -> str:
    """Render the baseline as deterministic PostgreSQL DDL plus SQL assets."""
    dialect = postgresql.dialect()
    parts: list[str] = []
    for table in Base.metadata.sorted_tables:
        parts.append(str(CreateTable(table).compile(dialect=dialect)).strip())
        for index in sorted(table.indexes, key=lambda item: item.name or ""):
            parts.append(str(CreateIndex(index).compile(dialect=dialect)).strip())
    for name in _SQL_RESOURCES:
        parts.append(f"-- {name}\n{(_RESOURCE_ROOT / name).read_text()}")
    return "\n\n".join(parts) + "\n"


def compute_schema_fingerprint() -> str:
    """Return the SHA-256 fingerprint of the rendered baseline."""
    return hashlib.sha256(render_schema_source().encode("utf-8")).hexdigest()


def current_head_revision() -> str:
    """Return the single Alembic head revision the baseline is pinned to."""
    config = Config(str(_BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(_BACKEND_ROOT / "alembic"))
    head = ScriptDirectory.from_config(config).get_current_head()
    if head is None:
        raise RuntimeError("Alembic has no current schema head")
    return head


def read_pin() -> tuple[str, str]:
    """Return the pinned ``(revision, fingerprint)`` pair."""
    revision, fingerprint = PIN_PATH.read_text().split()
    return revision, fingerprint


def write_pin() -> tuple[str, str]:
    """Write the current revision and fingerprint to the pin file."""
    revision = current_head_revision()
    fingerprint = compute_schema_fingerprint()
    PIN_PATH.write_text(f"{revision} {fingerprint}\n")
    return revision, fingerprint


def main(argv: list[str] | None = None) -> int:
    """Print the fingerprint, or rewrite the pin with ``--write``."""
    args = sys.argv[1:] if argv is None else argv
    if args == ["--write"]:
        revision, fingerprint = write_pin()
        print(f"Pinned {revision} {fingerprint}")
        return 0
    if args:
        print("usage: python -m app.db.current_schema.fingerprint [--write]", file=sys.stderr)
        return 2
    print(f"{current_head_revision()} {compute_schema_fingerprint()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
