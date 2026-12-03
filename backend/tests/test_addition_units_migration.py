"""Resolution and unit-evidence changes across the addition units migration."""

from fractions import Fraction

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType, Unit
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.unit_conversion import normalize_value
from app.services.unit_resolution import load_unit_resolver
from tests.migration_fixtures import _alembic, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "run_solutions_20261202_01"
REVISION = "addition_units_20261202_01"


@pytest.fixture
def target_and_engine(guarded_database):
    target = prepared_target(guarded_database, "addition_units", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        yield target, engine
    finally:
        engine.dispose()


def _amount_units(db):
    resolver = load_unit_resolver(db)
    return {symbol: resolver.resolve(symbol).unit for symbol in ("g", "mL")}


def test_the_amount_units_resolve_with_their_factors(target_and_engine):
    target, engine = target_and_engine
    with Session(engine) as db:
        assert _amount_units(db) == {"g": None, "mL": None}

    upgrade = _alembic(target, "upgrade", REVISION)

    assert upgrade.returncode == 0, upgrade.stderr
    with Session(engine) as db:
        units = _amount_units(db)
        assert {
            symbol: (unit.base_unit.symbol, unit.conversion_factor_ratio)
            for symbol, unit in units.items()
        } == {"g": ("kg", Fraction(1, 1000)), "mL": ("L", Fraction(1, 1000))}
        assert normalize_value(50, units["mL"], units["mL"].base_unit) == 0.05
        assert normalize_value(250, units["g"], units["g"].base_unit) == 0.25


def test_only_metrics_in_the_amount_trees_take_new_fingerprints(target_and_engine):
    target, engine = target_and_engine
    with Session(engine) as db:
        units = {
            unit.symbol: unit.id
            for unit in db.scalars(select(Unit).where(Unit.symbol.in_(("kg", "L", "g/L"))))
        }
        metrics = [
            MeasurementType(code=code, name=code, default_unit_id=units[symbol])
            for code, symbol in (("mass", "kg"), ("volume", "L"), ("concentration", "g/L"))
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
        "mass",
        "volume",
    }


def test_a_rerun_reuses_rows_of_the_same_meaning(target_and_engine):
    target, engine = target_and_engine
    first = _alembic(target, "upgrade", REVISION)
    assert first.returncode == 0, first.stderr
    with Session(engine) as db:
        ids = {symbol: unit.id for symbol, unit in _amount_units(db).items()}
        count = db.scalar(text("SELECT count(*) FROM units"))

    downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)
    assert downgrade.returncode == 0, downgrade.stderr
    rerun = _alembic(target, "upgrade", REVISION)

    assert rerun.returncode == 0, rerun.stderr
    with Session(engine) as db:
        assert {symbol: unit.id for symbol, unit in _amount_units(db).items()} == ids
        assert db.scalar(text("SELECT count(*) FROM units")) == count


@pytest.mark.parametrize(
    ("statement", "refusal"),
    [
        (
            (
                "INSERT INTO units (symbol, name, unit_type, base_unit_id, "
                "conversion_factor_numerator, conversion_factor_denominator) "
                "SELECT 'mL', 'mL', 'volume', id, 1, 100 FROM units WHERE symbol = 'L'"
            ),
            "Existing unit 'mL'",
        ),
        (
            "INSERT INTO unit_aliases (unit_id, alias) SELECT id, 'mL' FROM units WHERE symbol = 'L'",
            "Alias 'mL' already names unit",
        ),
    ],
    ids=["factor", "alias"],
)
def test_a_conflicting_row_is_refused_by_name(target_and_engine, statement, refusal):
    target, engine = target_and_engine
    with engine.begin() as connection:
        connection.execute(text(statement))

    upgrade = _alembic(target, "upgrade", REVISION)

    assert upgrade.returncode != 0
    assert refusal in upgrade.stderr
    with engine.connect() as connection:
        assert (
            connection.scalar(text("SELECT version_num FROM alembic_version")) == PREVIOUS_REVISION
        )
        assert connection.scalar(text("SELECT symbol FROM units WHERE symbol = 'g'")) is None


def test_downgrade_keeps_the_units(target_and_engine):
    target, engine = target_and_engine
    upgrade = _alembic(target, "upgrade", REVISION)
    assert upgrade.returncode == 0, upgrade.stderr

    downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)

    assert downgrade.returncode == 0, downgrade.stderr
    with Session(engine) as db:
        assert {symbol: unit.symbol for symbol, unit in _amount_units(db).items()} == {
            "g": "g",
            "mL": "mL",
        }
