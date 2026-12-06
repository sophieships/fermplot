"""Revision gas_flow_kinds_20261130_01 refuses the catalogs it cannot classify safely and
reuses or reviews the units and evidence it finds."""

from fractions import Fraction

import pytest
from sqlalchemy import create_engine, delete, select, text
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType, Run, Unit, UnitAlias, Workspace
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.unit_resolution import load_unit_resolver
from tests.channel_eligibility_fixtures import point_reasons
from tests.gas_flow_kinds_migration_fixtures import _revisions, _stored_factors
from tests.migration_fixtures import _alembic, prepared_target
from tests.scientific_read_fixtures import curated_measurement, establish_scientific_read_fixture

pytestmark = pytest.mark.integration


def _resolved_unit(db, spelling: str) -> Unit:
    unit = load_unit_resolver(db).resolve(spelling).unit
    assert unit is not None, spelling
    return unit


def test_upgrade_refuses_while_another_row_uses_l_per_min(guarded_database):
    revision, previous = _revisions(guarded_database)
    target = prepared_target(guarded_database, "quantity_kinds_lpm", previous)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO measurement_types (code, name, default_unit_id) VALUES "
                    "('pump_flow', 'Pump flow', (SELECT id FROM units WHERE symbol = 'L/min'))"
                )
            )

        upgrade = _alembic(target, "upgrade", revision)

        assert upgrade.returncode != 0
        assert "Unit 'L/min'" in upgrade.stderr
        assert "measurement_types.default_unit_id" in upgrade.stderr
        with engine.connect() as connection:
            assert (
                connection.execute(
                    text("SELECT count(*) FROM units WHERE symbol IN ('L/min', 'mol/h')")
                ).scalar_one()
                == 1
            )
    finally:
        engine.dispose()


def test_upgrade_refuses_a_conflicting_l_per_min_symbol_and_rolls_back(guarded_database):
    revision, previous = _revisions(guarded_database)
    target = prepared_target(guarded_database, "quantity_lpm_spelling", previous)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO units (symbol, name, unit_type) "
                    "VALUES ('L/min ', 'Padded liters per minute', 'volumetric_flow')"
                )
            )

        upgrade = _alembic(target, "upgrade", revision)

        assert upgrade.returncode != 0
        assert "RuntimeError: Unit 'L/min ' already claims the 'L/min' spelling" in upgrade.stderr
        with Session(engine) as db:
            assert db.scalar(text("SELECT version_num FROM alembic_version")) == (
                "quantity_kinds_20261127_01"
            )
            symbols = db.scalars(select(Unit.symbol).where(Unit.symbol.in_(("L/min", "L/min "))))
            assert set(symbols) == {"L/min", "L/min "}
    finally:
        engine.dispose()


def test_upgrade_refuses_a_gas_unit_spelling_that_means_something_else(guarded_database):
    revision, previous = _revisions(guarded_database)
    target = prepared_target(guarded_database, "quantity_kinds_spelling", previous)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO units (symbol, name, unit_type) "
                    "VALUES ('NL/min 0°C 1 atm', 'unreferenced', 'volumetric_flow')"
                )
            )

        upgrade = _alembic(target, "upgrade", revision)

        assert upgrade.returncode != 0
        assert "has no direct zero-offset conversion to 'mol/h'" in upgrade.stderr
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("factor", "offset"),
    [(Fraction(2), None), (None, Fraction(1))],
    ids=["factor", "offset"],
)
def test_upgrade_refuses_a_nonidentity_molar_flow_root(guarded_database, factor, offset):
    revision, previous = _revisions(guarded_database)
    target = prepared_target(guarded_database, "quantity_root", previous)
    engine = create_engine(target.migration_database_url)
    try:
        with Session(engine) as db:
            root = Unit(symbol="mol/h", name="Moles per hour", unit_type="molar_flow")
            root.set_conversion_factor(factor)
            root.set_conversion_offset(offset)
            db.add(root)
            db.commit()

        upgrade = _alembic(target, "upgrade", revision)

        assert upgrade.returncode != 0
        assert "Existing unit 'mol/h'" in upgrade.stderr
        assert "identity transform" in upgrade.stderr
        with Session(engine) as db:
            assert db.scalar(text("SELECT version_num FROM alembic_version")) == (
                "quantity_kinds_20261127_01"
            )
            assert _stored_factors(db) == {}
    finally:
        engine.dispose()


def test_upgrade_refuses_an_equivalent_two_edge_reference_and_rolls_back(guarded_database):
    revision, previous = _revisions(guarded_database)
    target = prepared_target(guarded_database, "quantity_chain", previous)
    engine = create_engine(target.migration_database_url)
    try:
        with Session(engine) as db:
            root = Unit(symbol="mol/h", name="Moles per hour", unit_type="molar_flow")
            hourly = Unit(
                symbol="NL/h 0°C 1 atm",
                name="Normal liters per hour",
                unit_type="molar_flow",
                base_unit=root,
            )
            hourly.set_conversion_factor(Fraction(48_250_000_000, 1_081_474_030_527))
            per_minute = Unit(
                symbol="NL/min 0°C 1 atm",
                name="Normal liters per minute",
                unit_type="molar_flow",
                base_unit=hourly,
            )
            per_minute.set_conversion_factor(Fraction(60))
            db.add(per_minute)
            db.commit()
            hourly_id = hourly.id

        upgrade = _alembic(target, "upgrade", revision)

        assert upgrade.returncode != 0
        assert "Existing unit 'NL/min 0°C 1 atm'" in upgrade.stderr
        assert "has no direct zero-offset conversion to 'mol/h'" in upgrade.stderr
        with Session(engine) as db:
            assert db.scalar(text("SELECT version_num FROM alembic_version")) == previous
            assert _stored_factors(db) == {"NL/h 0°C 1 atm": (48_250_000_000, 1_081_474_030_527)}
            unit = db.scalars(select(Unit).where(Unit.symbol == "NL/min 0°C 1 atm")).one()
            assert (unit.base_unit_id, unit.conversion_factor_numerator) == (hourly_id, 60)
    finally:
        engine.dispose()


def test_upgrade_reports_all_malformed_references_and_unregistered_descendants(guarded_database):
    revision, previous = _revisions(guarded_database)
    target = prepared_target(guarded_database, "quantity_diagnostics", previous)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "WITH root AS (INSERT INTO units (symbol, name, unit_type) "
                    "VALUES ('mol/h', 'Moles per hour', 'molar_flow') RETURNING id) "
                    "INSERT INTO units (symbol, name, unit_type, base_unit_id, "
                    "conversion_factor_numerator, conversion_factor_denominator) "
                    "SELECT symbol, symbol, 'molar_flow', id, 1, 1 FROM root CROSS JOIN "
                    "(VALUES ('NL/min 0°C 1 atm'), ('SL/h 20°C 1 atm'), ('vendor-flow')) AS entries(symbol)"
                )
            )

        upgrade = _alembic(target, "upgrade", revision)

        assert upgrade.returncode != 0
        diagnostic = upgrade.stderr.splitlines()[-1]
        assert "Existing unit 'NL/min 0°C 1 atm'" in diagnostic
        assert "Existing unit 'SL/h 20°C 1 atm'" in diagnostic
        assert "Unregistered units in the 'mol/h' tree: 'vendor-flow'" in diagnostic
    finally:
        engine.dispose()


def test_upgrade_makes_custom_metric_evidence_unreviewed_on_a_reused_flow_tree(guarded_database):
    _, previous = _revisions(guarded_database)
    target = prepared_target(guarded_database, "quantity_evidence", "head")
    engine = create_engine(target.migration_database_url)
    try:
        with Session(engine) as db:
            root = db.scalars(select(Unit).where(Unit.symbol == "mol/h")).one()
            db.execute(delete(Unit).where(Unit.base_unit_id == root.id))
            metric = MeasurementType(
                code="custom_flow", name="Custom flow", default_unit_id=root.id
            )
            run = Run(
                workspace_id=db.scalar(select(Workspace.id).order_by(Workspace.id).limit(1)),
                name="Custom flow evidence",
            )
            db.add_all([metric, run])
            db.flush()
            db.add(curated_measurement(run, metric, time_hours=0, value=2.0, quality="good"))
            db.flush()
            establish_scientific_read_fixture(db, run_ids=[run.id])
            run_id = run.id
            db.commit()
            before = point_reasons(db, run_id, unit_evidence_fingerprints(db))
            assert [list(source.values()) for source in before] == [[None], [None]]

        downgrade = _alembic(target, "downgrade", previous)
        assert downgrade.returncode == 0, downgrade.stderr
        upgrade = _alembic(target, "upgrade", "head")

        assert upgrade.returncode == 0, upgrade.stderr
        with Session(engine) as db:
            after = point_reasons(db, run_id, unit_evidence_fingerprints(db))
            assert [list(source.values()) for source in after] == [
                ["unit_evidence_unreviewed"],
                ["unit_evidence_unreviewed"],
            ]
    finally:
        engine.dispose()


def test_upgrade_refuses_unregistered_units_in_the_mol_per_hour_tree(guarded_database):
    revision, previous = _revisions(guarded_database)
    target = prepared_target(guarded_database, "quantity_bare", previous)
    engine = create_engine(target.migration_database_url)
    try:
        with Session(engine) as db:
            root = Unit(symbol="mol/h", name="Moles per hour", unit_type="molar_flow")
            unit = Unit(
                symbol="Nl/min",
                name="Vendor normal liters",
                unit_type="volumetric_flow",
                base_unit=root,
            )
            unit.set_conversion_factor(Fraction(1))
            nested = Unit(
                symbol="vendor-flow",
                name="Vendor flow",
                unit_type="molar_flow",
                base_unit=unit,
            )
            nested.set_conversion_factor(Fraction(1))
            db.add(nested)
            db.commit()

        upgrade = _alembic(target, "upgrade", revision)

        assert upgrade.returncode != 0
        assert "RuntimeError:" in upgrade.stderr
        assert "'Nl/min'" in upgrade.stderr
        assert "'vendor-flow'" in upgrade.stderr
        with Session(engine) as db:
            assert db.scalar(text("SELECT version_num FROM alembic_version")) == (
                "quantity_kinds_20261127_01"
            )
            assert _stored_factors(db) == {"Nl/min": (1, 1)}
    finally:
        engine.dispose()


def test_upgrade_preserves_a_volumetric_root_with_a_bare_flow_symbol(guarded_database):
    revision, previous = _revisions(guarded_database)
    target = prepared_target(guarded_database, "quantity_volumetric", previous)
    engine = create_engine(target.migration_database_url)
    try:
        with Session(engine) as db:
            unit = Unit(symbol="Nl/min", name="Vendor normal liters", unit_type="volumetric_flow")
            db.add(unit)
            db.flush()
            db.add(UnitAlias(alias="SL/hour", unit=unit))
            db.commit()
            unit_id = unit.id

        upgrade = _alembic(target, "upgrade", revision)

        assert upgrade.returncode == 0, upgrade.stderr
        with Session(engine) as db:
            unit = db.scalars(select(Unit).where(Unit.symbol == "Nl/min")).one()
            assert unit.id == unit_id
            assert (unit.name, unit.unit_type, unit.base_unit_id, unit.conversion_factor_ratio) == (
                "Vendor normal liters",
                "volumetric_flow",
                None,
                None,
            )
            assert (
                db.scalar(select(UnitAlias.alias).where(UnitAlias.unit_id == unit.id)) == "SL/hour"
            )
    finally:
        engine.dispose()


def test_downgrade_restores_l_per_min_over_a_standalone_unit_alias(guarded_database):
    revision, previous = _revisions(guarded_database)
    target = prepared_target(guarded_database, "quantity_legacy_alias", previous)
    engine = create_engine(target.migration_database_url)
    try:
        with Session(engine) as db:
            unit = Unit(symbol="Nl/min", name="Vendor normal liters", unit_type="volumetric_flow")
            db.add(UnitAlias(alias="L/min", unit=unit))
            db.commit()
            assert _resolved_unit(db, "L/min").symbol == "L/min"

        upgrade = _alembic(target, "upgrade", revision)

        assert upgrade.returncode == 0, upgrade.stderr
        with Session(engine) as db:
            assert _resolved_unit(db, "L/min").symbol == "Nl/min"

        downgrade = _alembic(target, "downgrade", previous)

        assert downgrade.returncode == 0, downgrade.stderr
        with Session(engine) as db:
            restored = _resolved_unit(db, "L/min")
            assert (restored.symbol, restored.unit_type, restored.base_unit_id) == (
                "L/min",
                "volumetric_flow",
                None,
            )
            alias = db.scalars(select(UnitAlias).where(UnitAlias.alias == "L/min")).one()
            assert alias.unit_id == db.scalar(select(Unit.id).where(Unit.symbol == "Nl/min"))
    finally:
        engine.dispose()


def test_upgrade_reuses_a_qualified_unit_and_removes_aliases_from_the_molar_tree(guarded_database):
    revision, previous = _revisions(guarded_database)
    target = prepared_target(guarded_database, "quantity_alias", previous)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            unit_id = connection.execute(
                text(
                    "WITH root AS (INSERT INTO units (symbol, name, unit_type, "
                    "conversion_factor_numerator, conversion_factor_denominator, "
                    "conversion_offset_numerator, conversion_offset_denominator) "
                    "VALUES ('mol/h', 'Moles per hour', 'molar_flow', 1, 1, 0, 1) RETURNING id) "
                    "INSERT INTO units (symbol, name, unit_type, base_unit_id, "
                    "conversion_factor_numerator, conversion_factor_denominator) "
                    "SELECT 'SL/h 20°C 1 atm', 'Vendor standard liters per hour', 'molar_flow', id, "
                    "144750000000, 3481978166381 FROM root RETURNING id"
                )
            ).scalar_one()
            connection.execute(
                text(
                    "INSERT INTO unit_aliases (alias, unit_id) VALUES "
                    "('sL/hr', :id), ('sL/hr@20°C', :id), ('SL/h at 20°C and 1 atm', :id), "
                    "('SL/min 20°C 1 atm', (SELECT id FROM units WHERE symbol = 'mol/h'))"
                ),
                {"id": unit_id},
            )

        upgrade = _alembic(target, "upgrade", revision)
        assert upgrade.returncode == 0, upgrade.stderr
        with Session(engine) as db:
            assert (
                db.scalars(
                    select(UnitAlias.alias).where(
                        UnitAlias.alias.in_(
                            ("sL/hr", "sL/hr@20°C", "SL/h at 20°C and 1 atm", "SL/min 20°C 1 atm")
                        )
                    )
                ).all()
                == []
            )
            assert _resolved_unit(db, "SL/h 20°C 1 atm").id == unit_id
            assert _resolved_unit(db, "SL/min 20°C 1 atm").conversion_factor_ratio == Fraction(
                8_685_000_000_000, 3_481_978_166_381
            )
    finally:
        engine.dispose()


def test_upgrade_refuses_a_reference_alias_outside_the_molar_tree(guarded_database):
    revision, previous = _revisions(guarded_database)
    target = prepared_target(guarded_database, "quantity_outside_alias", previous)
    engine = create_engine(target.migration_database_url)
    try:
        with Session(engine) as db:
            unit = Unit(symbol="Nl/min", name="Vendor normal liters", unit_type="volumetric_flow")
            db.add(UnitAlias(alias="SL/min 20°C 1 atm", unit=unit))
            db.commit()

        upgrade = _alembic(target, "upgrade", revision)

        assert upgrade.returncode != 0
        assert "Alias 'SL/min 20°C 1 atm' already names unit" in upgrade.stderr
        with Session(engine) as db:
            assert _resolved_unit(db, "SL/min 20°C 1 atm").symbol == "Nl/min"
    finally:
        engine.dispose()
