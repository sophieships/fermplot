"""A metric states the kind of quantity it reports and the species it is a quantity of (#2083)."""

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import IntegrityError

from app.db.database import SessionLocal
from app.db.seeds.runner import seed_metrics
from app.models.domain import Unit
from scripts.synth_data.models import RunRecipe
from scripts.synth_data.organisms.registry import SIMULATORS
from tests.factories.catalogue_metrics import catalog_state, create_metric
from tests.factories.platform_admins import commit_platform_admin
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


@pytest.fixture
def client(requires_postgres, api_client):
    return api_client(principal=commit_platform_admin("Catalog Admin"))


@pytest.fixture
def seeded(requires_postgres):
    with SessionLocal() as db:
        seed_metrics(db)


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
                "Product mass in vessel",
                ["Product", "Product (kg)", OLD_PRODUCT_NAME],
                4,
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
            assert (
                next(row.snapshot["name"] for row in revisions if row.code == "product")
                == OLD_PRODUCT_NAME
            )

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
        "unknown_kind",
        "species_on_volume",
        "amount_without_species",
        "species_without_kind",
        "upper_case_species",
        "leading_digit_species",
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


def _served_classification(client) -> dict[str, tuple[str | None, str]]:
    response = client.get("/api/metrics", params={"limit": 200})
    assert response.status_code == 200, response.text
    return {
        metric["code"]: (metric["species"], metric["quantity_kind"])
        for metric in response.json()["metrics"]
        if metric["quantity_kind"] is not None or metric["species"] is not None
    }


def test_a_fresh_seed_serves_the_classification_and_leaves_the_rest_unclassified(seeded, client):
    assert _served_classification(client) == CLASSIFIED | {
        "product_cell_content": ("product", "cell_content"),
        "product_mass_fraction": ("product", "mass_fraction"),
        "product_active_titer": ("product", "active_titer"),
        "od_600": ("biomass", "optical_density"),
        "base_weight": (None, "cumulative_mass_delivered"),
        "feed_delivered": (None, "cumulative_mass_delivered"),
        "feed_volume_rate": (None, "vessel_volume_feed_rate"),
        "feed_volume_rate_per_liter": (None, "broth_volume_feed_rate"),
        "feed_mass_rate": (None, "vessel_mass_feed_rate"),
        "feed_mass_rate_per_liter": (None, "broth_mass_feed_rate"),
        "vessel_weight": (None, "vessel_mass"),
        "inlet_o2_percent": ("oxygen", "inlet_gas_fraction"),
        "inlet_co2_percent": ("carbon_dioxide", "inlet_gas_fraction"),
        "inlet_n2_percent": ("dinitrogen", "inlet_gas_fraction"),
        "inlet_ar_percent": ("argon", "inlet_gas_fraction"),
        "inlet_h2o_percent": ("water", "inlet_gas_fraction"),
        "o2_percent": ("oxygen", "outlet_gas_fraction"),
        "co2_percent": ("carbon_dioxide", "outlet_gas_fraction"),
        "n2_percent": ("dinitrogen", "outlet_gas_fraction"),
        "ar_percent": ("argon", "outlet_gas_fraction"),
        "h2o_percent": ("water", "outlet_gas_fraction"),
        "our": ("oxygen", "volumetric_consumption_rate"),
        "cer": ("carbon_dioxide", "volumetric_evolution_rate"),
        "o2_uptake_total": ("oxygen", "cumulative_net_gas_exchange"),
        "co2_release_total": ("carbon_dioxide", "cumulative_net_gas_exchange"),
        "broth_density": (None, "density"),
        "feed_bottle_mass": (None, "bottle_mass"),
        "base_bottle_mass": (None, "bottle_mass"),
        "acid_bottle_mass": (None, "bottle_mass"),
        "airflow_lpm": (None, "inlet_gas_flow"),
        "o2_flow": (None, "inlet_gas_flow"),
        "co2_flow": (None, "inlet_gas_flow"),
        "airflow_setpoint": (None, "inlet_gas_flow_setpoint"),
        "o2_flow_setpoint": (None, "inlet_gas_flow_setpoint"),
        "co2_flow_setpoint": (None, "inlet_gas_flow_setpoint"),
        "off_gas_flow": (None, "outlet_gas_flow"),
        "analyser_sample_flow": (None, "analyser_sample_flow"),
        "vessel_our": ("oxygen", "vessel_consumption_rate"),
        "vessel_cer": ("carbon_dioxide", "vessel_evolution_rate"),
    }

    product = client.get("/api/metrics/product").json()
    assert product["display_name"] == "Product mass in vessel"


SPECIES_REQUIRED = {
    "code": "metric_species_required",
    "field": "species",
    "quantity_kind": "concentration",
}
SPECIES_ON_VOLUME = {
    "code": "metric_species_not_allowed",
    "field": "species",
    "quantity_kind": "volume",
}
SPECIES_WITHOUT_KIND = {
    "code": "metric_species_not_allowed",
    "field": "species",
    "quantity_kind": None,
}


@pytest.mark.parametrize(
    "method, path",
    [("POST", "/api/metrics"), ("PUT", "/api/metrics/qk_plain")],
    ids=["create", "update"],
)
@pytest.mark.parametrize(
    "classification, field, refusal",
    [
        ({"quantity_kind": "rate"}, "quantity_kind", None),
        ({"quantity_kind": "concentration", "species": "Glucose"}, "species", None),
        ({"quantity_kind": "concentration", "species": "g" * 51}, "species", None),
        ({"quantity_kind": "volume", "species": "glucose"}, "species", SPECIES_ON_VOLUME),
        ({"quantity_kind": "concentration"}, "species", SPECIES_REQUIRED),
        ({"species": "glucose"}, "species", SPECIES_WITHOUT_KIND),
    ],
    ids=[
        "unknown_kind",
        "malformed_species",
        "long_species",
        "species_on_volume",
        "amount_without_species",
        "species_without_kind",
    ],
)
def test_an_invalid_classification_is_refused_naming_the_field_and_writes_nothing(
    client, method, path, classification, field, refusal
):
    create_metric("qk_plain")
    before = catalog_state()

    response = client.request(method, path, json={"display_name": "Qk Fresh", **classification})

    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    if refusal is None:
        assert [error["loc"] for error in detail] == [["body", field]]
    else:
        assert detail == refusal
    assert catalog_state() == before


def test_new_species_and_plain_kinds_enforce_pairing_on_writes(client):
    created = client.post(
        "/api/metrics",
        json={
            "display_name": "Qk Argon Fraction",
            "quantity_kind": "outlet_gas_fraction",
            "species": "argon",
        },
    )
    assert created.status_code == 201, created.text

    path = "/api/metrics/qk_argon_fraction"
    required = client.put(path, json={"species": None})
    forbidden = client.put(path, json={"quantity_kind": "bottle_mass"})

    assert (required.status_code, required.json()["detail"]) == (
        422,
        {
            "code": "metric_species_required",
            "field": "species",
            "quantity_kind": "outlet_gas_fraction",
        },
    )
    assert (forbidden.status_code, forbidden.json()["detail"]) == (
        422,
        {"code": "metric_species_not_allowed", "field": "species", "quantity_kind": "bottle_mass"},
    )
    stored = client.get(path).json()
    assert (stored["quantity_kind"], stored["species"]) == ("outlet_gas_fraction", "argon")


def test_an_edit_is_checked_against_the_stored_half_of_the_pair(client):
    create_metric("qk_glucose", quantity_kind="concentration", species="glucose")
    before = catalog_state()

    to_volume = client.put("/api/metrics/qk_glucose", json={"quantity_kind": "volume"})
    no_species = client.put("/api/metrics/qk_glucose", json={"species": None})

    assert (to_volume.status_code, to_volume.json()["detail"]) == (422, SPECIES_ON_VOLUME)
    assert (no_species.status_code, no_species.json()["detail"]) == (422, SPECIES_REQUIRED)
    assert catalog_state() == before


def test_create_gas_flow_metric_requires_moles_per_hour(client):
    with SessionLocal() as db:
        percent_id = db.scalar(select(Unit.id).where(Unit.symbol == "%"))
        molar_flow_id = db.scalar(select(Unit.id).where(Unit.symbol == "mol/h"))
    metric = {"display_name": "Qk Inlet Flow", "quantity_kind": "inlet_gas_flow"}
    before = catalog_state()

    refused = client.post("/api/metrics", json={**metric, "default_unit_id": str(percent_id)})

    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == {
        "code": "metric_gas_flow_unit_not_molar",
        "field": "default_unit_id",
    }
    assert catalog_state() == before

    created = client.post("/api/metrics", json={**metric, "default_unit_id": str(molar_flow_id)})

    assert created.status_code == 201, created.text
    assert created.json()["code"] == "qk_inlet_flow"
    unit = client.get(f"/api/units/{created.json()['default_unit_id']}")
    assert unit.json()["symbol"] == "mol/h"


def test_edit_gas_flow_metric_checks_the_resulting_kind_and_unit(client):
    with SessionLocal() as db:
        percent_id = db.scalar(select(Unit.id).where(Unit.symbol == "%"))
        molar_flow_id = db.scalar(select(Unit.id).where(Unit.symbol == "mol/h"))
        reference_id = db.scalar(select(Unit.id).where(Unit.symbol == "SL/min 20°C 1 atm"))
    create_metric("qk_reclassified", default_unit_id=percent_id)
    path = "/api/metrics/qk_reclassified"

    refused = client.put(path, json={"quantity_kind": "outlet_gas_flow"})
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["code"] == "metric_gas_flow_unit_not_molar"
    assert client.get(path).json()["quantity_kind"] is None

    edited = client.put(
        path, json={"quantity_kind": "outlet_gas_flow", "default_unit_id": str(molar_flow_id)}
    )
    assert edited.status_code == 200, edited.text

    for default_unit_id in (str(reference_id), None):
        refused = client.put(path, json={"default_unit_id": default_unit_id})
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"]["code"] == "metric_gas_flow_unit_not_molar"
    stored = client.get(path).json()
    unit = client.get(f"/api/units/{stored['default_unit_id']}")
    assert unit.json()["symbol"] == "mol/h"


def test_create_stores_the_classification_and_an_edit_records_the_old_values(client):
    created = client.post(
        "/api/metrics",
        json={"display_name": "Qk Lactose", "quantity_kind": "concentration", "species": "lactose"},
    )
    assert created.status_code == 201, created.text
    assert (created.json()["quantity_kind"], created.json()["species"]) == (
        "concentration",
        "lactose",
    )

    edited = client.put(
        "/api/metrics/qk_lactose",
        json={"quantity_kind": "cumulative_amount_delivered", "species": "glucose"},
    )
    cleared = client.put("/api/metrics/qk_lactose", json={"quantity_kind": None, "species": None})

    assert edited.status_code == 200, edited.text
    assert (edited.json()["version"], edited.json()["quantity_kind"], edited.json()["species"]) == (
        2,
        "cumulative_amount_delivered",
        "glucose",
    )
    assert (cleared.json()["version"], cleared.json()["quantity_kind"]) == (3, None)
    history = client.get("/api/metrics/qk_lactose/history")
    assert history.status_code == 200, history.text
    assert sorted(
        (entry["version"], entry["snapshot"]["quantity_kind"], entry["snapshot"]["species"])
        for entry in history.json()
    ) == [
        (1, "concentration", "lactose"),
        (2, "cumulative_amount_delivered", "glucose"),
    ]


def _resolved_codes(client, columns: list[str]) -> dict[str, str]:
    response = client.post("/api/metrics/resolve", json={"column_names": columns})
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["unresolved"], body["ambiguous"]) == ([], {})
    return {column: metric["code"] for column, metric in body["resolved"].items()}


def test_vessel_mass_headers_resolve_to_product_and_cumulative_headers_stay_unresolved(
    seeded, client
):
    response = client.post(
        "/api/metrics/resolve",
        json={
            "column_names": [
                "Cumulative Product Mass (kg)",
                "Cumulative Product [kg]",
                "Product (kg)",
                "Product Mass in Vessel (kg)",
            ],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["unresolved"] == ["Cumulative Product Mass (kg)", "Cumulative Product [kg]"]
    assert body["ambiguous"] == {}
    assert {header: metric["code"] for header, metric in body["resolved"].items()} == {
        "Product (kg)": "product",
        "Product Mass in Vessel (kg)": "product",
    }


def test_every_column_the_synthetic_generator_emits_resolves_to_a_seeded_metric(seeded, client):
    columns = sorted(
        {
            column
            for model_key, simulate in SIMULATORS.items()
            # Each family declares its columns up front; a coarse step only shortens the run.
            for group in simulate(RunRecipe(model_key=model_key, dt_h=0.5)).series_groups
            for column in group["metrics"]
        }
    )

    assert set(_resolved_codes(client, columns)) == set(columns)
