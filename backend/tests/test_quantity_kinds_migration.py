"""The quantity catalog migration preserves metric history and species name ownership."""

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.services.platform_commands import lock_catalog
from app.services.species import CATALOG_LOCK
from tests.migration_fixtures import _alembic, alembic_config, prepared_target

pytestmark = pytest.mark.integration

REVISION = "quantity_kinds_20261127_01"
PREVIOUS_REVISION = "mapping_unit_origin_20261129_01"


def test_upgrade_and_downgrade_snapshot_the_child_codes_and_priorities(guarded_database):
    target = prepared_target(guarded_database, "quantity_kinds", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO measurement_types (code, name, current_version) VALUES "
                    "('o2_percent', 'Off-gas oxygen', 2), ('od_600', 'OD600', 1), ('ph', 'pH', 1)"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO metric_hierarchies (parent_metric_id, child_metric_id, priority) "
                    "SELECT parent.id, child.id, CASE child.code WHEN 'ph' THEN 2 ELSE 7 END "
                    "FROM measurement_types parent CROSS JOIN measurement_types child "
                    "WHERE parent.code = 'o2_percent' AND child.code IN ('od_600', 'ph')"
                )
            )

        upgrade = _alembic(target, "upgrade", REVISION)
        assert upgrade.returncode == 0, upgrade.stderr
        with engine.connect() as connection:
            assert connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalars().all() == ["quantity_kinds_20261127_01"]
            assert connection.execute(
                text("SELECT formula, alternative_names FROM species WHERE code = 'argon'")
            ).one() == ("Ar", ["Ar"])

        downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgrade.returncode == 0, downgrade.stderr
        with engine.connect() as connection:
            rows = connection.execute(
                text(
                    "SELECT r.version, r.snapshot FROM metric_revisions r JOIN measurement_types m "
                    "ON m.id = r.measurement_type_id WHERE m.code = 'o2_percent' ORDER BY r.version"
                )
            ).all()
            assert [
                (
                    row.version,
                    row.snapshot["quantity_kind"],
                    row.snapshot["species"],
                    row.snapshot["sub_metrics"],
                )
                for row in rows
            ] == [
                (2, None, None, [{"code": "ph", "priority": 2}, {"code": "od_600", "priority": 7}]),
                (
                    3,
                    "outlet_gas_fraction",
                    "oxygen",
                    [{"code": "ph", "priority": 2}, {"code": "od_600", "priority": 7}],
                ),
            ]
            assert connection.execute(
                text(
                    "SELECT current_version, quantity_kind, species FROM measurement_types "
                    "WHERE code = 'o2_percent'"
                )
            ).one() == (4, None, None)
            assert (
                connection.execute(
                    text("SELECT formula FROM species WHERE code = 'argon'")
                ).scalar_one()
                == "Ar"
            )

        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(
                text(
                    "UPDATE measurement_types SET quantity_kind = 'bottle_mass' WHERE code = 'o2_percent'"
                )
            )
    finally:
        engine.dispose()


def test_upgrade_refuses_an_existing_owner_of_the_folded_argon_alias(guarded_database):
    target = prepared_target(guarded_database, "argon_alias", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO species (code, name, alternative_names) "
                    """VALUES ('custom_argon', 'Custom argon', '[" aR "]'::jsonb)"""
                )
            )

        refused = _alembic(target, "upgrade", REVISION)

        assert refused.returncode != 0
        assert "Species 'custom_argon' already owns the name 'Ar'" in refused.stderr
        with engine.connect() as connection:
            assert connection.execute(
                text("SELECT code FROM species WHERE code IN ('argon', 'custom_argon')")
            ).scalars().all() == ["custom_argon"]
    finally:
        engine.dispose()


def test_upgrade_waits_for_the_species_writer_before_inserting_argon(guarded_database):
    target = prepared_target(guarded_database, "argon_lock", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        with Session(engine) as writer, writer.begin():
            lock_catalog(writer, CATALOG_LOCK)
            blocked = _alembic(target, "upgrade", REVISION)
            assert blocked.returncode != 0
            assert "canceling statement due to lock timeout" in blocked.stderr
            assert (
                writer.execute(text("SELECT code FROM species WHERE code = 'argon'"))
                .scalars()
                .all()
                == []
            )

        upgraded = _alembic(target, "upgrade", REVISION)
        assert upgraded.returncode == 0, upgraded.stderr
        with engine.connect() as connection:
            assert connection.execute(
                text("SELECT alternative_names FROM species WHERE code = 'argon'")
            ).scalar_one() == ["Ar"]
    finally:
        engine.dispose()


def test_migration_replay_keeps_the_original_snapshot_fields(guarded_database, monkeypatch):
    target = prepared_target(guarded_database, "frozen_snapshot", PREVIOUS_REVISION)
    config = alembic_config(target.migration_database_url)
    revision = ScriptDirectory.from_config(config).get_revision("quantity_kinds_20261127_01")
    assert revision is not None
    monkeypatch.setattr(revision.module, "_SNAPSHOT_FIELDS", ("code", "name"), raising=False)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO measurement_types (code, name, description) "
                    "VALUES ('o2_percent', 'Off-gas oxygen', 'Measured at the outlet')"
                )
            )
            with Operations.context(MigrationContext.configure(connection)):
                revision.module.upgrade()
                revision.module.downgrade()
            assert connection.execute(
                text(
                    "SELECT snapshot ->> 'description', snapshot ->> 'quantity_kind', "
                    "snapshot ->> 'species' FROM metric_revisions ORDER BY version"
                )
            ).all() == [
                ("Measured at the outlet", None, None),
                ("Measured at the outlet", "outlet_gas_fraction", "oxygen"),
            ]
    finally:
        engine.dispose()
