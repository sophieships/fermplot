"""Coverage for the mammalian cell-culture unit catalog migration."""

import importlib.util
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

BACKEND_ROOT = Path(__file__).resolve().parents[1]
MIGRATION_PATH = BACKEND_ROOT / "alembic" / "versions" / "0014_cell_culture_units.py"

# Symbols the v3 company corpus emits for mammalian processes. These are the exact
# measurements_raw.unit_raw values, so a rename here silently reintroduces the
# unresolved-unit gap the migration exists to close.
EXPECTED_SYMBOLS = {
    "mM",
    "10^6 cells/mL",
    "10^6 cell day/mL",
    "pg/cell/day",
    "mOsm/kg",
    "cP",
    "um",
    "AU/mL",
}

# units.symbol is varchar(20) in the v0.1 baseline.
SYMBOL_COLUMN_LIMIT = 20


def _load_migration():
    spec = importlib.util.spec_from_file_location("cell_culture_units", MIGRATION_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _alembic_config(db_url: str) -> Config:
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", db_url)
    return config


def test_catalog_covers_every_corpus_symbol():
    """Define exactly the symbols the corpus reports, with no duplicates."""
    module = _load_migration()
    symbols = [symbol for symbol, _, _ in module.CELL_CULTURE_UNITS]

    assert set(symbols) == EXPECTED_SYMBOLS
    assert len(symbols) == len(set(symbols))


def test_symbols_fit_the_column():
    """Keep every symbol within the units.symbol length limit."""
    module = _load_migration()

    for symbol, _, _ in module.CELL_CULTURE_UNITS:
        assert len(symbol) <= SYMBOL_COLUMN_LIMIT, symbol


def test_every_unit_declares_a_name_and_type():
    """Require a populated name and unit_type so the catalog stays queryable."""
    module = _load_migration()

    for symbol, name, unit_type in module.CELL_CULTURE_UNITS:
        assert name.strip(), symbol
        assert unit_type.strip(), symbol


def test_insert_is_idempotent_by_symbol():
    """Guard the ON CONFLICT clause that lets the migration re-run safely."""
    module = _load_migration()
    source = MIGRATION_PATH.read_text()

    assert "ON CONFLICT (symbol) DO NOTHING" in source
    assert module.down_revision == "0013_ingestion_snapshot_repair"


@pytest.mark.integration
def test_upgrade_inserts_units_and_downgrade_removes_them(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    """Should add every symbol on upgrade and withdraw them on downgrade."""
    db_url = guarded_database.migration_database_url
    config = _alembic_config(db_url)
    engine = create_engine(db_url)
    monkeypatch.setenv("DATABASE_URL", db_url)

    def present_symbols() -> set[str]:
        with engine.connect() as conn:
            return {
                row[0]
                for row in conn.execute(
                    text("SELECT symbol FROM units WHERE symbol = ANY(:symbols)"),
                    {"symbols": sorted(EXPECTED_SYMBOLS)},
                )
            }

    try:
        command.upgrade(config, "0014_cell_culture_units")
        assert present_symbols() == EXPECTED_SYMBOLS

        command.downgrade(config, "0013_ingestion_snapshot_repair")
        assert present_symbols() == set()
    finally:
        # Leave the shared disposable database at head for later integration tests.
        command.upgrade(config, "head")
        engine.dispose()
        monkeypatch.delenv("DATABASE_URL", raising=False)
