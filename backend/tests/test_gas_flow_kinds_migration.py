"""Gas flow and whole-vessel rates extend the quantity catalog independently."""

from fractions import Fraction

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.services.scientific_catalog import unit_evidence_fingerprints
from tests.gas_flow_kinds_migration_fixtures import _revisions, _stored_factors
from tests.migration_fixtures import _alembic, prepared_target

_SEEDED = {
    "airflow_lpm": "L/min",
    "airflow_setpoint": None,
    "o2_flow": None,
    "o2_flow_setpoint": None,
    "co2_flow": None,
    "co2_flow_setpoint": None,
    "off_gas_flow": None,
    "analyser_sample_flow": None,
    "vessel_our": None,
    "vessel_cer": None,
    "base_weight": "kg",
    "glucose": "g/L",
}
_CLASSIFIED = {
    "airflow_lpm": ("inlet_gas_flow", None, "mol/h"),
    "airflow_setpoint": ("inlet_gas_flow_setpoint", None, None),
    "o2_flow": ("inlet_gas_flow", None, None),
    "o2_flow_setpoint": ("inlet_gas_flow_setpoint", None, None),
    "co2_flow": ("inlet_gas_flow", None, None),
    "co2_flow_setpoint": ("inlet_gas_flow_setpoint", None, None),
    "off_gas_flow": ("outlet_gas_flow", None, None),
    "analyser_sample_flow": ("analyser_sample_flow", None, None),
    "vessel_our": ("vessel_consumption_rate", "oxygen", None),
    "vessel_cer": ("vessel_evolution_rate", "carbon_dioxide", None),
    "base_weight": ("cumulative_mass_delivered", None, "kg"),
    "glucose": ("concentration", "glucose", "g/L"),
}
_MOLAR_FLOW_PER_LITRE_PER_MINUTE = {
    "NL/min 0°C 1 atm": 2.67690,
    "SL/min 20°C 1 atm": 2.49427,
    "SL/min 20°C 100 kPa": 2.46165,
}


def _seed(connection) -> None:
    for code, symbol in _SEEDED.items():
        connection.execute(
            text(
                "INSERT INTO measurement_types (code, name, description, default_unit_id, "
                "current_version, quantity_kind, species) VALUES (:code, :code, :description, "
                "(SELECT id FROM units WHERE symbol = :symbol), 2, :kind, :species)"
            ),
            {
                "code": code,
                "symbol": symbol,
                "description": "Air flow rate in liters per minute"
                if code == "airflow_lpm"
                else None,
                "kind": {
                    "glucose": "concentration",
                    "base_weight": "cumulative_mass_delivered",
                }.get(code),
                "species": "glucose" if code == "glucose" else None,
            },
        )


def _stored(connection) -> dict:
    rows = connection.execute(
        text(
            "SELECT m.code, m.quantity_kind, m.species, u.symbol FROM measurement_types m "
            "LEFT JOIN units u ON u.id = m.default_unit_id"
        )
    ).all()
    return {row.code: (row.quantity_kind, row.species, row.symbol) for row in rows}


def _molar_flows(connection) -> dict[str, Fraction]:
    return {symbol: Fraction(*factor) for symbol, factor in _stored_factors(connection).items()}


@pytest.mark.integration
def test_upgrade_classifies_moves_airflow_to_mol_per_hour_and_downgrade_restores(
    guarded_database,
):
    revision, previous = _revisions(guarded_database)
    target = prepared_target(guarded_database, "gas_flow_kinds", previous)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            _seed(connection)
            connection.execute(
                text(
                    "INSERT INTO metric_hierarchies (parent_metric_id, child_metric_id, priority) "
                    "SELECT parent.id, child.id, 2 FROM measurement_types parent "
                    "CROSS JOIN measurement_types child "
                    "WHERE parent.code = 'airflow_lpm' AND child.code = 'glucose'"
                )
            )
        with Session(engine) as db:
            before = unit_evidence_fingerprints(db)
            codes = {
                str(metric_id): code
                for code, metric_id in db.execute(
                    text("SELECT code, id FROM measurement_types")
                ).all()
            }

        upgrade = _alembic(target, "upgrade", revision)
        assert upgrade.returncode == 0, upgrade.stderr

        with engine.connect() as connection:
            assert _stored(connection) == _CLASSIFIED
            flows = _molar_flows(connection)
            assert _stored_factors(connection) == {
                "NL/min 0°C 1 atm": (965_000_000_000, 360_491_343_509),
                "NL/h 0°C 1 atm": (48_250_000_000, 1_081_474_030_527),
                "SL/min 20°C 1 atm": (8_685_000_000_000, 3_481_978_166_381),
                "SL/h 20°C 1 atm": (144_750_000_000, 3_481_978_166_381),
                "SL/min 21.1°C 1 atm": (1_737_000_000_000, 699_008_750_099),
                "SL/h 21.1°C 1 atm": (28_950_000_000, 699_008_750_099),
                "SL/min 25°C 1 atm": (8_685_000_000_000, 3_541_367_185_081),
                "SL/h 25°C 1 atm": (144_750_000_000, 3_541_367_185_081),
                "SL/min 20°C 100 kPa": (60_000_000_000_000, 24_373_847_164_667),
                "SL/h 20°C 100 kPa": (1_000_000_000_000, 24_373_847_164_667),
            }
            assert connection.execute(
                text(
                    "SELECT name FROM units WHERE symbol IN ('NL/min 0°C 1 atm', "
                    "'SL/h 20°C 1 atm') ORDER BY symbol"
                )
            ).scalars().all() == [
                "normal liters per minute at 0 °C and 101.325 kPa",
                "standard liters per hour at 20 °C and 101.325 kPa",
            ]
            assert {
                symbol: round(float(flows[symbol]), 5)
                for symbol in _MOLAR_FLOW_PER_LITRE_PER_MINUTE
            } == _MOLAR_FLOW_PER_LITRE_PER_MINUTE
            assert float(flows["NL/min 0°C 1 atm"] / flows["SL/min 20°C 1 atm"]) == (
                pytest.approx(24.055 / 22.414, rel=1e-5)
            )
            assert (
                connection.execute(
                    text("SELECT count(*) FROM units WHERE symbol = 'L/min'")
                ).scalar_one()
                == 0
            )
            airflow = connection.execute(
                text(
                    "SELECT m.description, m.current_version, r.version, r.snapshot "
                    "FROM measurement_types m JOIN metric_revisions r "
                    "ON r.measurement_type_id = m.id WHERE m.code = 'airflow_lpm'"
                )
            ).one()
            assert (airflow.description, airflow.current_version, airflow.version) == (
                "Air flow into the vessel",
                3,
                2,
            )
            assert airflow.snapshot["quantity_kind"] is None
            assert airflow.snapshot["sub_metrics"] == [{"code": "glucose", "priority": 2}]
            assert (
                connection.execute(
                    text(
                        "SELECT count(*) FROM metric_revisions r JOIN measurement_types m "
                        "ON m.id = r.measurement_type_id WHERE m.code = 'glucose'"
                    )
                ).scalar_one()
                == 0
            )
        with Session(engine) as db:
            after = unit_evidence_fingerprints(db)
        moved = {codes[metric_id] for metric_id in before if before[metric_id] != after[metric_id]}
        assert moved == {"airflow_lpm"}

        for kind, species in (("inlet_gas_flow", "oxygen"), ("outlet_gas_fraction", None)):
            with pytest.raises(IntegrityError), engine.begin() as connection:
                connection.execute(
                    text(
                        "INSERT INTO measurement_types (code, name, quantity_kind, species) "
                        "VALUES ('probe_gas', 'Probe', :kind, :species)"
                    ),
                    {"kind": kind, "species": species},
                )

        downgrade = _alembic(target, "downgrade", previous)
        assert downgrade.returncode == 0, downgrade.stderr

        with engine.connect() as connection:
            assert _stored(connection) == {
                "airflow_lpm": (None, None, "L/min"),
                "airflow_setpoint": (None, None, None),
                "o2_flow": (None, None, None),
                "o2_flow_setpoint": (None, None, None),
                "co2_flow": (None, None, None),
                "co2_flow_setpoint": (None, None, None),
                "off_gas_flow": (None, None, None),
                "analyser_sample_flow": (None, None, None),
                "vessel_our": (None, None, None),
                "vessel_cer": (None, None, None),
                "base_weight": ("cumulative_mass_delivered", None, "kg"),
                "glucose": ("concentration", "glucose", "g/L"),
            }
            assert (
                connection.execute(
                    text("SELECT description FROM measurement_types WHERE code = 'airflow_lpm'")
                ).scalar_one()
                == "Air flow rate in liters per minute"
            )
            snapshot = connection.execute(
                text(
                    "SELECT r.snapshot FROM metric_revisions r JOIN measurement_types m "
                    "ON m.id = r.measurement_type_id WHERE m.code = 'airflow_lpm' AND r.version = 3"
                )
            ).scalar_one()
            assert snapshot["quantity_kind"] == "inlet_gas_flow"
            assert snapshot["sub_metrics"] == [{"code": "glucose", "priority": 2}]
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(
                text(
                    "UPDATE measurement_types SET quantity_kind = 'vessel_consumption_rate', species = 'oxygen' "
                    "WHERE code = 'vessel_our'"
                )
            )

        again = _alembic(target, "upgrade", revision)
        assert again.returncode == 0, again.stderr
        with engine.connect() as connection:
            assert _stored(connection) == _CLASSIFIED
            assert len(_molar_flows(connection)) == 10
    finally:
        engine.dispose()


@pytest.mark.integration
@pytest.mark.parametrize("prior_default", ["mol/h", None], ids=["molar-default", "no-default"])
def test_downgrade_restores_airflows_prior_default(guarded_database, prior_default):
    revision, previous = _revisions(guarded_database)
    target = prepared_target(guarded_database, "airflow_prior_default", previous)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO units (symbol, name, unit_type) "
                    "VALUES ('mol/h', 'Moles per hour', 'molar_flow')"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO measurement_types (code, name, default_unit_id) "
                    "VALUES ('airflow_lpm', 'Airflow', (SELECT id FROM units WHERE symbol = :symbol))"
                ),
                {"symbol": prior_default},
            )

        upgrade = _alembic(target, "upgrade", revision)
        assert upgrade.returncode == 0, upgrade.stderr
        with engine.connect() as connection:
            assert _stored(connection) == {"airflow_lpm": ("inlet_gas_flow", None, "mol/h")}

        downgrade = _alembic(target, "downgrade", previous)
        assert downgrade.returncode == 0, downgrade.stderr
        with engine.connect() as connection:
            assert _stored(connection) == {"airflow_lpm": (None, None, prior_default)}
    finally:
        engine.dispose()


@pytest.mark.integration
def test_downgrade_restores_prior_vessel_classification_and_keeps_airflow_description(
    guarded_database,
):
    revision, previous = _revisions(guarded_database)
    target = prepared_target(guarded_database, "gas_flow_prior_catalog", previous)
    engine = create_engine(target.migration_database_url)
    catalog_rows = text("""
        SELECT m.code, m.quantity_kind, m.species, m.reported_as, m.description, u.symbol
        FROM measurement_types m LEFT JOIN units u ON u.id = m.default_unit_id
        ORDER BY m.code
    """)
    try:
        with engine.begin() as connection:
            connection.execute(
                text("""
                    INSERT INTO measurement_types
                        (code, name, quantity_kind, species, reported_as, description,
                         default_unit_id)
                    VALUES
                        ('vessel_our', 'Vessel OUR', 'volumetric_consumption_rate', 'oxygen',
                         'carbon_dioxide', NULL, NULL),
                        ('vessel_cer', 'Vessel CER', 'volumetric_evolution_rate', 'oxygen',
                         'carbon_dioxide', NULL, NULL),
                        ('airflow_lpm', 'Airflow', NULL, NULL, NULL, 'Air flow into the vessel',
                         (SELECT id FROM units WHERE symbol = 'L/min'))
                """)
            )

        upgrade = _alembic(target, "upgrade", revision)
        assert upgrade.returncode == 0, upgrade.stderr
        with engine.connect() as connection:
            assert connection.execute(catalog_rows).all() == [
                ("airflow_lpm", "inlet_gas_flow", None, None, "Air flow into the vessel", "mol/h"),
                ("vessel_cer", "vessel_evolution_rate", "carbon_dioxide", None, None, None),
                ("vessel_our", "vessel_consumption_rate", "oxygen", "carbon_dioxide", None, None),
            ]

        downgrade = _alembic(target, "downgrade", previous)
        assert downgrade.returncode == 0, downgrade.stderr
        with engine.connect() as connection:
            assert connection.execute(catalog_rows).all() == [
                ("airflow_lpm", None, None, None, "Air flow into the vessel", "L/min"),
                (
                    "vessel_cer",
                    "volumetric_evolution_rate",
                    "oxygen",
                    "carbon_dioxide",
                    None,
                    None,
                ),
                (
                    "vessel_our",
                    "volumetric_consumption_rate",
                    "oxygen",
                    "carbon_dioxide",
                    None,
                    None,
                ),
            ]
    finally:
        engine.dispose()


@pytest.mark.integration
def test_downgrade_keeps_a_reporting_basis_edit_the_previous_schema_accepts(guarded_database):
    revision, previous = _revisions(guarded_database)
    target = prepared_target(guarded_database, "gas_flow_later_edit", previous)
    engine = create_engine(target.migration_database_url)
    vessel_rates = text("""
        SELECT code, quantity_kind, species, reported_as FROM measurement_types
        WHERE code IN ('vessel_our', 'vessel_cer') ORDER BY code
    """)
    try:
        with engine.begin() as connection:
            connection.execute(
                text("""
                    INSERT INTO measurement_types (code, name, quantity_kind, species, reported_as)
                    VALUES
                        ('vessel_our', 'Vessel OUR', 'volumetric_consumption_rate', 'oxygen',
                         'carbon_dioxide'),
                        ('vessel_cer', 'Vessel CER', 'volumetric_evolution_rate', 'oxygen',
                         'carbon_dioxide')
                """)
            )
        upgrade = _alembic(target, "upgrade", revision)
        assert upgrade.returncode == 0, upgrade.stderr
        with engine.begin() as connection:
            connection.execute(
                text(
                    "UPDATE measurement_types SET reported_as = 'nitrogen' WHERE code = 'vessel_our'"
                )
            )
            connection.execute(
                text(
                    "UPDATE measurement_types SET reported_as = 'oxygen' WHERE code = 'vessel_cer'"
                )
            )

        downgrade = _alembic(target, "downgrade", previous)

        assert downgrade.returncode == 0, downgrade.stderr
        with engine.connect() as connection:
            assert connection.execute(vessel_rates).all() == [
                ("vessel_cer", "volumetric_evolution_rate", "oxygen", "carbon_dioxide"),
                ("vessel_our", "volumetric_consumption_rate", "oxygen", "nitrogen"),
            ]
    finally:
        engine.dispose()
