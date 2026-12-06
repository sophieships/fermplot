"""The seed inserts the missing seeded species and metrics and never changes an existing one."""

import pytest
from click.testing import CliRunner
from sqlalchemy import create_engine, delete, func, select, text

from app.db.database import SessionLocal
from app.db.seeds import species as species_seed
from app.db.seeds.metrics import get_metrics
from app.db.seeds.runner import cli, seed_metrics
from app.db.seeds.species_rows import SEED, seed_rows
from app.models.domain import AuditLog, MeasurementType, Species, SpeciesPart, SpeciesRevision, Unit
from app.services.scientific_catalog import read_catalog_epoch
from app.services.species import FIELDS
from tests.factories.catalogue_metrics import catalog_state
from tests.factories.platform_admins import commit_platform_admin
from tests.migration_fixtures import _alembic, prepared_target
from tests.unit_resolution_support import (
    adopt_default_units,
    create_run,
    ingest,
    normalized_rows,
    prepare_ingest_env,
)

pytestmark = pytest.mark.integration


def _seed(dry_run: bool = False) -> None:
    with SessionLocal() as db:
        seed_metrics(db, dry_run)


def _empty_the_metric_catalog() -> None:
    with SessionLocal() as db:
        db.execute(text("DELETE FROM metric_mappings"))
        db.execute(text("DELETE FROM measurement_types"))
        db.commit()


def _stored(code: str) -> MeasurementType:
    with SessionLocal() as db:
        return db.execute(select(MeasurementType).where(MeasurementType.code == code)).scalar_one()


def test_an_admin_edit_of_a_seeded_metric_survives_the_seed(requires_postgres, api_client):
    client = api_client(principal=commit_platform_admin("Seed Admin"))
    response = client.put(
        "/api/metrics/ph",
        json={
            "display_name": "Culture pH",
            "description": "Edited by an administrator",
            "alternative_names": ["pH"],
        },
    )
    assert response.status_code == 200, response.text
    edited = catalog_state()

    _seed()

    assert catalog_state().revisions == edited.revisions
    metric = _stored("ph")
    assert (metric.name, metric.description, metric.alternative_names) == (
        "Culture pH",
        "Edited by an administrator",
        ["pH"],
    )
    assert metric.current_version == edited.metrics["ph"].current_version
    assert metric.updated_at == edited.metrics["ph"].updated_at


def test_the_seed_inserts_every_seeded_metric_into_an_empty_catalog(requires_postgres):
    _empty_the_metric_catalog()

    _seed()

    with SessionLocal() as db:
        stored = {
            row.code: (row.name, row.description, row.alternative_names, row.current_version)
            for row in db.scalars(select(MeasurementType))
        }
    assert stored == {
        metric["code"]: (metric["name"], metric["description"], metric["alternative_names"], 1)
        for metric in get_metrics()
    }
    assert catalog_state().revisions == ()


def test_the_seed_and_the_quantity_kinds_revision_classify_the_new_catalog_alike(
    requires_postgres,
    guarded_database,
):
    expected = {
        "od_600": ("optical_density", "biomass", None),
        "base_weight": ("cumulative_mass_delivered", None, None),
        "feed_delivered": ("cumulative_mass_delivered", None, None),
        "vessel_weight": ("vessel_mass", None, None),
        "inlet_o2_percent": ("inlet_gas_fraction", "oxygen", None),
        "inlet_co2_percent": ("inlet_gas_fraction", "carbon_dioxide", None),
        "inlet_n2_percent": ("inlet_gas_fraction", "dinitrogen", None),
        "inlet_ar_percent": ("inlet_gas_fraction", "argon", None),
        "inlet_h2o_percent": ("inlet_gas_fraction", "water", None),
        "o2_percent": ("outlet_gas_fraction", "oxygen", None),
        "co2_percent": ("outlet_gas_fraction", "carbon_dioxide", None),
        "n2_percent": ("outlet_gas_fraction", "dinitrogen", None),
        "ar_percent": ("outlet_gas_fraction", "argon", None),
        "h2o_percent": ("outlet_gas_fraction", "water", None),
        "our": ("volumetric_consumption_rate", "oxygen", None),
        "cer": ("volumetric_evolution_rate", "carbon_dioxide", None),
        "o2_uptake_total": ("cumulative_net_gas_exchange", "oxygen", None),
        "co2_release_total": ("cumulative_net_gas_exchange", "carbon_dioxide", None),
        "broth_density": ("density", None, None),
        "feed_bottle_mass": ("bottle_mass", None, None),
        "base_bottle_mass": ("bottle_mass", None, None),
        "acid_bottle_mass": ("bottle_mass", None, None),
    }
    classifications = text(
        "SELECT code, quantity_kind, species, reported_as FROM measurement_types "
        "WHERE code = ANY(:codes)"
    )
    codes = list(expected)
    target = prepared_target(guarded_database, "seed_kinds", "mapping_unit_origin_20261129_01")
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text("INSERT INTO measurement_types (code, name) VALUES (:code, :code)"),
                [{"code": code} for code in codes],
            )
        upgrade = _alembic(target, "upgrade", "head")
        assert upgrade.returncode == 0, upgrade.stderr
        with engine.connect() as connection:
            assert {
                row.code: tuple(row[1:])
                for row in connection.execute(classifications, {"codes": codes})
            } == expected
    finally:
        engine.dispose()

    _empty_the_metric_catalog()
    _seed()

    with SessionLocal() as db:
        assert {
            row.code: tuple(row[1:]) for row in db.execute(classifications, {"codes": codes})
        } == expected
    assert _stored("inlet_h2o_percent").description == "Water vapor percentage in the inlet gas"
    assert _stored("h2o_percent").description == "Water vapor percentage in off-gas"


def test_the_seeded_catalog_cannot_convert_dissolved_oxygen_from_mmhg_to_percent(
    requires_postgres, client, monkeypatch, tmp_path
):
    api_key = prepare_ingest_env(monkeypatch, tmp_path)
    adopt_default_units({"do": "%"})
    run_id = create_run("Dissolved oxygen reported as pressure")
    detail = ingest(
        client,
        api_key,
        "oxygen-pressure.csv",
        "Time (h),DO (mmHg)\n0,40\n",
        run_id,
    )
    assert detail["status"] == "completed", detail

    (row,) = normalized_rows(run_id, "DO (mmHg)")
    with SessionLocal() as db:
        percent_id = db.scalars(select(Unit.id).where(Unit.symbol == "%")).one()
    percent_reading = row.value_numeric if row.unit_id == percent_id else None
    assert percent_reading is None


def test_a_dry_run_writes_nothing(requires_postgres):
    _empty_the_metric_catalog()

    _seed(dry_run=True)

    assert catalog_state().metrics == {}


def test_the_metrics_command_seeds_an_empty_catalog(requires_postgres):
    _empty_the_metric_catalog()

    result = CliRunner().invoke(cli, ["metrics"])

    assert result.exit_code == 0, result.output
    assert set(catalog_state().metrics) == {metric["code"] for metric in get_metrics()}


def _empty_the_species_catalog() -> None:
    _empty_the_metric_catalog()
    with SessionLocal() as db:
        db.execute(text("DELETE FROM species_parts"))
        db.execute(text("DELETE FROM species_revisions"))
        db.execute(text("DELETE FROM species"))
        db.commit()


def test_the_metrics_command_seeds_every_species_row_and_part_into_an_empty_catalog(
    requires_postgres,
):
    _empty_the_species_catalog()

    result = CliRunner().invoke(cli, ["metrics"])

    assert result.exit_code == 0, result.output
    assert "0 refused" in result.output
    rows = seed_rows()
    with SessionLocal() as db:
        stored = {
            row.code: {field: getattr(row, field) for field in FIELDS}
            for row in db.scalars(select(Species))
        }
        parts = set(
            db.execute(
                select(SpeciesPart.species_code, SpeciesPart.gives_species, SpeciesPart.gives_moles)
            ).tuples()
        )
        audited = db.scalar(
            select(func.count()).select_from(AuditLog).where(AuditLog.target_type == "species")
        )
        revised = db.scalar(select(func.count()).select_from(SpeciesRevision))
    assert stored == {row.fields["code"]: row.fields for row in rows}
    assert parts == {
        (row.fields["code"], species, moles) for row in rows for species, moles in row.parts
    }
    assert (audited, revised) == (0, 0)


def test_a_seed_with_nothing_missing_writes_nothing_and_keeps_the_catalogue_epoch(
    requires_postgres,
):
    _seed()
    with SessionLocal() as db:
        before = read_catalog_epoch(db)
    state = catalog_state()

    _seed()

    with SessionLocal() as db:
        assert read_catalog_epoch(db) == before
    assert catalog_state() == state


def test_the_metrics_command_adds_only_the_published_compositions_to_the_previous_seed(
    requires_postgres,
):
    added = {
        "biomass_ecoli_mg1655_glucose_limited",
        "biomass_ecoli_mg1655_ammonium_limited",
        "biomass_scerevisiae_cenpk_glucose_limited",
        "biomass_scerevisiae_ec1118_anaerobic_must",
        "biomass_kphaffii_x33_glucose_limited",
        "biomass_kphaffii_x33_glycerol_limited",
        "biomass_kphaffii_x33_methanol_limited",
        "biomass_bsubtilis_rb50_nitrogen_limited",
        "biomass_pchrysogenum_bcb1_penicillin_v",
        "biomass_cho_tf70r_low_glucose",
    }
    timestamps = select(Species.code, Species.updated_at)
    with SessionLocal() as db:
        db.execute(delete(Species).where(Species.code.in_(added)))
        db.commit()
        before = dict(db.execute(timestamps).tuples().all())
        epoch = read_catalog_epoch(db)

    result = CliRunner().invoke(cli, ["metrics"])

    assert result.exit_code == 0, result.output
    with SessionLocal() as db:
        after = dict(db.execute(timestamps).tuples().all())
        subtilis = db.get(Species, "biomass_bsubtilis_rb50_nitrogen_limited")
        assert read_catalog_epoch(db) > epoch
    assert after.keys() - before.keys() == added
    assert {code: timestamp for code, timestamp in after.items() if code not in added} == before
    assert subtilis is not None
    assert (subtilis.formula, subtilis.carbon_fraction, subtilis.nitrogen_fraction) == (
        None,
        0.4839,
        0.1242,
    )


def test_a_seed_row_the_checks_refuse_fails_the_command_and_names_the_row(
    requires_postgres, monkeypatch, tmp_path
):
    seed = tmp_path / "species.csv"
    seed.write_text(
        SEED.read_text(encoding="utf-8")
        + "probe_sugar,Dextrose,,,0,,,,,,,,,,yes,\n"
        + "probe_salt,Probe salt,ClNa,molecular,0,,sodium,1,,,,,,,yes,\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(species_seed, "SEED", seed)
    _empty_the_metric_catalog()

    result = CliRunner().invoke(cli, ["metrics"])

    assert result.exit_code == 1
    assert "species probe_sugar: {'code': 'species_name_taken', 'name': 'Dextrose'}" in (
        result.output
    )
    assert "species probe_salt: {'code': 'species_parts_unbalanced'" in result.output
    with SessionLocal() as db:
        assert (
            db.scalars(
                select(Species.code).where(Species.code.in_(["probe_sugar", "probe_salt"]))
            ).all()
            == []
        )
    assert catalog_state().metrics == {}


def test_a_seed_row_meets_the_seed_rows_accepted_before_it(
    requires_postgres, monkeypatch, tmp_path
):
    seed = tmp_path / "species.csv"
    seed.write_text(
        SEED.read_text(encoding="utf-8")
        + "probe_ion,Probe ion,Cl,molecular,-1,,,,,,,,,,no,\n"
        + "probe_twin,PROBE ION,Cl,molecular,-1,,,,,,,,,,no,\n"
        + "probe_salt,Probe salt,ClNa,molecular,0,,probe_ion|sodium,1|1,,,,,,,no,\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(species_seed, "SEED", seed)

    refused = CliRunner().invoke(cli, ["metrics"])
    seed.write_text(
        "".join(
            line
            for line in seed.read_text(encoding="utf-8").splitlines(keepends=True)
            if not line.startswith("probe_twin,")
        ),
        encoding="utf-8",
    )
    created = CliRunner().invoke(cli, ["metrics"])

    assert refused.exit_code == 1
    assert "species probe_twin: {'code': 'species_name_taken', 'name': 'PROBE ION'}" in (
        refused.output
    )
    assert "[CREATE] species probe_salt" in refused.output
    assert created.exit_code == 0, created.output
    with SessionLocal() as db:
        assert set(
            db.execute(
                select(SpeciesPart.gives_species, SpeciesPart.gives_moles).where(
                    SpeciesPart.species_code == "probe_salt"
                )
            ).tuples()
        ) == {("probe_ion", 1.0), ("sodium", 1.0)}
