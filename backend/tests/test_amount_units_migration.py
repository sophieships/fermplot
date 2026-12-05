"""Resolution and unit-evidence changes across the amount units migration."""

from fractions import Fraction

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType, Unit
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.unit_conversion import normalize_value, units_share_dimension
from app.services.unit_resolution import load_unit_resolver
from tests.migration_fixtures import _alembic, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "run_calibrations_20261202_01"
REVISION = "amount_units_20261204_01"
SYMBOLS = ("mg", "mol", "mmol", "ml")


@pytest.fixture
def target_and_engine(guarded_database):
    target = prepared_target(guarded_database, "amount_units", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        yield target, engine
    finally:
        engine.dispose()


def _resolved(db):
    resolver = load_unit_resolver(db)
    return {symbol: resolver.resolve(symbol).unit for symbol in SYMBOLS}


def test_the_amount_units_resolve_with_their_factors(target_and_engine):
    target, engine = target_and_engine
    with Session(engine) as db:
        assert _resolved(db) == dict.fromkeys(SYMBOLS)

    upgrade = _alembic(target, "upgrade", REVISION)

    assert upgrade.returncode == 0, upgrade.stderr
    with Session(engine) as db:
        units = _resolved(db)
        kilogram = db.scalars(select(Unit).where(Unit.symbol == "kg")).one()
        assert units["mol"].base_unit is None
        assert {
            symbol: (units[symbol].base_unit.symbol, units[symbol].conversion_factor_ratio)
            for symbol in ("mg", "mmol", "ml")
        } == {
            "mg": ("kg", Fraction(1, 1_000_000)),
            "mmol": ("mol", Fraction(1, 1000)),
            "ml": ("L", Fraction(1, 1000)),
        }
        assert units["ml"].symbol == "mL"
        assert normalize_value(250, units["mg"], kilogram) == pytest.approx(0.00025)
        assert normalize_value(1500, units["mmol"], units["mol"]) == 1.5
        assert not units_share_dimension(units["mmol"], kilogram)


def test_only_metrics_in_the_mass_tree_take_new_fingerprints(target_and_engine):
    target, engine = target_and_engine
    with Session(engine) as db:
        units = {
            unit.symbol: unit.id
            for unit in db.scalars(select(Unit).where(Unit.symbol.in_(("kg", "L", "mM"))))
        }
        metrics = [
            MeasurementType(code=code, name=code, default_unit_id=units[symbol])
            for code, symbol in (("mass", "kg"), ("volume", "L"), ("concentration", "mM"))
        ]
        db.add_all(metrics)
        db.flush()
        ids = {metric.code: str(metric.id) for metric in metrics}
        db.commit()
        before = unit_evidence_fingerprints(db)

    upgrade = _alembic(target, "upgrade", REVISION)

    assert upgrade.returncode == 0, upgrade.stderr
    with Session(engine) as db:
        after = unit_evidence_fingerprints(db)
    assert {code for code, metric_id in ids.items() if before[metric_id] != after[metric_id]} == {
        "mass"
    }


def test_a_rerun_reuses_rows_of_the_same_meaning(target_and_engine):
    target, engine = target_and_engine
    first = _alembic(target, "upgrade", REVISION)
    assert first.returncode == 0, first.stderr
    with Session(engine) as db:
        ids = {symbol: unit.id for symbol, unit in _resolved(db).items()}
        counts = (
            db.scalar(text("SELECT count(*) FROM units")),
            db.scalar(text("SELECT count(*) FROM unit_aliases")),
        )

    downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)
    assert downgrade.returncode == 0, downgrade.stderr
    with Session(engine) as db:
        assert {symbol: unit.id for symbol, unit in _resolved(db).items()} == ids
    rerun = _alembic(target, "upgrade", REVISION)

    assert rerun.returncode == 0, rerun.stderr
    with Session(engine) as db:
        assert {symbol: unit.id for symbol, unit in _resolved(db).items()} == ids
        assert (
            db.scalar(text("SELECT count(*) FROM units")),
            db.scalar(text("SELECT count(*) FROM unit_aliases")),
        ) == counts


@pytest.mark.parametrize(
    ("statement", "refusal"),
    [
        (
            (
                "INSERT INTO units (symbol, name, unit_type, base_unit_id, "
                "conversion_factor_numerator, conversion_factor_denominator) "
                "SELECT 'mg', 'mg', 'mass', id, 1, 1000 FROM units WHERE symbol = 'kg'"
            ),
            "Existing unit 'mg'",
        ),
        (
            (
                "INSERT INTO units (symbol, name, unit_type, base_unit_id, "
                "conversion_factor_numerator, conversion_factor_denominator) "
                "SELECT 'mol', 'mol', 'amount', id, 1, 1 FROM units WHERE symbol = 'kg'"
            ),
            "Existing unit 'mol'",
        ),
        (
            "INSERT INTO units (symbol, name, unit_type) VALUES ('mmol', 'mmol', 'concentration')",
            "Existing unit 'mmol'",
        ),
        (
            "INSERT INTO unit_aliases (unit_id, alias) SELECT id, 'ml' FROM units WHERE symbol = 'L'",
            "Alias 'ml' already names unit",
        ),
        (
            "INSERT INTO units (symbol, name, unit_type) VALUES (' ml ', 'ml', 'volume')",
            "Unit ' ml ' already claims the 'ml' spelling",
        ),
    ],
    ids=["factor", "root", "type", "alias", "unit"],
)
def test_a_conflicting_row_is_refused_by_name(target_and_engine, statement, refusal):
    target, engine = target_and_engine
    with engine.begin() as connection:
        connection.execute(text(statement))
        units = connection.scalar(text("SELECT count(*) FROM units"))

    upgrade = _alembic(target, "upgrade", REVISION)

    assert upgrade.returncode != 0
    assert refusal in upgrade.stderr
    with engine.connect() as connection:
        assert (
            connection.scalar(text("SELECT version_num FROM alembic_version")) == PREVIOUS_REVISION
        )
        assert connection.scalar(text("SELECT count(*) FROM units")) == units
