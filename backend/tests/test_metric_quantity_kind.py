"""A metric states the kind of quantity it reports and the species it is a quantity of (#2083)."""

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from app.db.database import SessionLocal
from tests.migration_fixtures import _alembic, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "parser_csv_v3_20261114_01"
REVISION = "metric_quantity_20261115_01"
OLD_PRODUCT_NAME = "Cumulative product mass"

CLASSIFIED = {
    "glucose": ("glucose", "concentration"),
    "amino_acids": ("amino_acids", "concentration"),
    "lactate_conc": ("lactate", "concentration"),
    "ammonia_conc": ("ammonia", "concentration"),
    "glutamine_conc": ("glutamine", "concentration"),
    "glutamate_conc": ("glutamate", "concentration"),
    "acetate_conc": ("acetate", "concentration"),
    "methanol_conc": ("methanol", "concentration"),
    "glycerol_conc": ("glycerol", "concentration"),
    "ethanol_conc": ("ethanol", "concentration"),
    "penicillin_conc": ("penicillin", "concentration"),
    "lactose_conc": ("lactose", "concentration"),
    "total_nitrogen": ("nitrogen", "concentration"),
    "product_concentration": ("product", "concentration"),
    "dry_cell_weight": ("biomass", "concentration"),
    "viable_cell_density": ("viable_cells", "concentration"),
    "product": ("product", "amount_in_vessel"),
    "glucose_delivered": ("glucose", "cumulative_amount_delivered"),
    "amino_acids_delivered": ("amino_acids", "cumulative_amount_delivered"),
    "glycerol_delivered": ("glycerol", "cumulative_amount_delivered"),
    "methanol_delivered": ("methanol", "cumulative_amount_delivered"),
    "vessel_volume": (None, "volume"),
    "sampled_volume": (None, "cumulative_volume_withdrawn"),
}
UNCLASSIFIED = ("od_600", "feed_delivered", "vessel_weight", "co2_percent", "yield")


def test_migration_from_the_previous_head_classifies_and_downgrade_keeps_the_rename(
    guarded_database,
):
    target = prepared_target(guarded_database, "quantity_kind", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)

    def stored(connection):
        rows = connection.execute(
            text("SELECT code, species, quantity_kind FROM measurement_types")
        )
        return {
            row.code: (row.species, row.quantity_kind)
            for row in rows
            if row.quantity_kind is not None or row.species is not None
        }

    def product(connection):
        return connection.execute(
            text(
                "SELECT name, alternative_names, current_version FROM measurement_types "
                "WHERE code = 'product'"
            )
        ).one()

    try:
        with engine.begin() as connection:
            for code in (*CLASSIFIED, *UNCLASSIFIED):
                connection.execute(
                    text(
                        "INSERT INTO measurement_types (code, name, alternative_names, "
                        "current_version) VALUES (:code, :name, CAST(:names AS jsonb), 3)"
                    ),
                    {
                        "code": code,
                        "name": OLD_PRODUCT_NAME if code == "product" else code,
                        "names": '["Product", "Product (kg)"]' if code == "product" else "[]",
                    },
                )

        upgrade = _alembic(target, "upgrade", REVISION)
        assert upgrade.returncode == 0, upgrade.stderr
        with engine.connect() as connection:
            assert stored(connection) == CLASSIFIED
            assert tuple(product(connection)) == (
                "Product mass in vessel", ["Product", "Product (kg)", OLD_PRODUCT_NAME], 4
            )
            revisions = connection.execute(
                text(
                    "SELECT mt.code, r.version, r.snapshot FROM metric_revisions r "
                    "JOIN measurement_types mt ON mt.id = r.measurement_type_id"
                )
            ).all()
            assert {row.code for row in revisions} == set(CLASSIFIED)
            assert all(
                (row.version, row.snapshot["quantity_kind"], row.snapshot["species"])
                == (3, None, None)
                for row in revisions
            )
            assert next(
                row.snapshot["name"] for row in revisions if row.code == "product"
            ) == OLD_PRODUCT_NAME

        downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgrade.returncode == 0, downgrade.stderr
        with engine.begin() as connection:
            assert product(connection).name == "Product mass in vessel"
            connection.execute(
                text("UPDATE measurement_types SET name = 'Titer mass' WHERE code = 'product'")
            )

        again = _alembic(target, "upgrade", REVISION)
        assert again.returncode == 0, again.stderr
        with engine.connect() as connection:
            assert stored(connection) == CLASSIFIED
            assert product(connection).name == "Titer mass"
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    "quantity_kind, species",
    [
        ("rate", None),
        ("volume", "glucose"),
        ("concentration", None),
        (None, "glucose"),
        ("concentration", "Glucose"),
        ("concentration", "9glucose"),
    ],
    ids=[
        "unknown_kind", "species_on_volume", "amount_without_species", "species_without_kind",
        "upper_case_species", "leading_digit_species",
    ],
)
def test_the_database_refuses_an_invalid_classification_written_directly(
    requires_postgres, quantity_kind, species
):
    with SessionLocal() as db, pytest.raises(IntegrityError):
        db.execute(
            text(
                "INSERT INTO measurement_types (code, name, quantity_kind, species) "
                "VALUES ('qk_direct', 'Direct', :quantity_kind, :species)"
            ),
            {"quantity_kind": quantity_kind, "species": species},
        )
