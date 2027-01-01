"""Release units and lab-owned mappings for seeded analyser metrics."""

import json
from pathlib import Path

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.db.seeds import analytes
from app.db.seeds.process_signals import PROCESS_SIGNALS
from app.db.seeds.runner import seed_metrics
from app.models.domain import MeasurementType
from app.services.metric_resolver import MetricResolver
from app.services.scientific_catalog import metric_species_formulas
from app.services.unit_resolution import (
    assay_canonical_value,
    assay_species_basis,
    load_unit_resolver,
)
from tests.factories.catalogue_metrics import create_metric
from tests.unit_resolution_support import (
    adopt_default_units,
    channel_rows,
    create_run,
    ingest,
    keyed,
    mapping_for,
    prepare_ingest_env,
)

pytestmark = pytest.mark.integration

STARTER = json.loads(Path(analytes.__file__).with_name("starter.json").read_text())["metrics"]


def test_each_seeded_concentration_has_a_mass_and_molar_assay_basis(requires_postgres):
    codes = {item["code"] for item in analytes.ANALYTE_METRICS}
    adopt_default_units({code: STARTER[code] for code in codes})
    with SessionLocal() as db:
        metrics = db.scalars(select(MeasurementType).where(MeasurementType.code.in_(codes))).all()
        units = load_unit_resolver(db)
        formulas = metric_species_formulas(db, metrics)
        assert {m.code for m in metrics} == codes
        for metric in metrics:
            canonical = units.canonical_unit(metric)
            assert canonical is not None
            accepted = units.accepted_symbols(metric, formulas)
            if metric.code == "ldh_activity":
                assert "U/L" in accepted and "g/L" not in accepted
                continue
            assert {"g/L", "mM"} <= set(accepted), metric.code
            for symbol in ("g/L", "mM"):
                source = units.resolve(symbol).unit
                basis = assay_species_basis(metric, canonical, source, formulas)
                value = assay_canonical_value(metric, canonical, source, 1.0, basis)
                assert value is not None and value > 0, metric.code
                reverse = assay_species_basis(metric, source, canonical, formulas)
                assert assay_canonical_value(
                    metric, source, canonical, value, reverse
                ) == pytest.approx(1.0)


def test_controller_units_and_tags_are_separate_from_measured_channels(requires_postgres):
    codes = {item["code"] for item in PROCESS_SIGNALS}
    adopt_default_units({code: STARTER[code] for code in codes})
    with SessionLocal() as db:
        units = load_unit_resolver(db)
        resolver = MetricResolver(db, units)
        rows = db.scalars(select(MeasurementType).where(MeasurementType.code.in_(codes))).all()
        assert {row.code for row in rows} == codes
        for row in rows:
            canonical = units.canonical_unit(row)
            assert canonical is not None and canonical.symbol == STARTER[row.code]
        for name, code in (
            ("pH", "ph"),
            ("DO", "do"),
            ("Temperature", "temperature"),
            ("Agitation", "agitation"),
            ("Air Flow", "airflow_lpm"),
        ):
            measured = resolver.resolve(name).metric
            assert measured is not None and measured.code == code
            target = "airflow_setpoint" if code == "airflow_lpm" else f"{code}_setpoint"
            setpoint = resolver.resolve(f"{name} SP").metric
            assert setpoint is not None and setpoint.code == target
        for heading in ("Redox (mV)", "ORP [mV]"):
            result = resolver.resolve(heading)
            assert result.metric is None
            assert [m.code for m, _ in result.candidates] == ["redox_potential"]


def test_short_forms_offer_the_competing_assays(requires_postgres):
    with SessionLocal() as db:
        resolver = MetricResolver(db)
        for term, codes in {
            "Gly": {"glycine_conc", "glycerol_conc"},
            "Asn": {"asparagine_conc", "aspartate_conc"},
            "Mal": {"malate_conc", "maltose_conc"},
            "But": {"butanol_conc", "butyrate_conc"},
            "Pro": {"proline_conc", "product_concentration"},
            "Iron": {"ferrous_conc", "ferric_conc"},
        }.items():
            result = resolver.resolve(term, "g/L")
            assert result.metric is None
            assert {m.code for m, _ in result.candidates} == codes, term


def test_picker_finds_translations_and_instrument_names(
    requires_postgres, api_client, principal_factory
):
    client = api_client(principal=principal_factory())
    for name, code in {
        "Verdünnungsrate": "dilution_rate",
        "pH.SP": "ph_setpoint",
        "L-lysine": "lysine_conc",
        "Zitronensäure": "citrate_conc",
        "Acide succinique": "succinate_conc",
        "Xilosa": "xylose_conc",
        "Na+": "sodium_conc",
        "2,3-Butanediol": "butanediol_23_conc",
        "ASNLB": "asparagine_conc",
        "LDH2D": "ldh_activity",
    }.items():
        response = client.get("/api/metrics", params={"search": name, "limit": 50})
        assert response.status_code == 200, response.text
        assert code in {row["code"] for row in response.json()["metrics"]}, name


def test_seeding_missing_analytes_keeps_a_confirmed_mapping(
    requires_postgres, client, monkeypatch, tmp_path
):
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    with SessionLocal() as db:
        lysine = db.scalars(
            select(MeasurementType).where(MeasurementType.code == "lysine_conc")
        ).one()
        db.delete(lysine)
        db.commit()
    heading = "L-lysine (g/L)"
    first = create_run("prior assay")
    text = f"Time (h),pH,{heading}\n0,7,2.5\n1,7.1,2.8\n"
    ingest(client, auth, "prior.csv", text, first)
    original = mapping_for(first, heading)
    answer = client.patch(
        f"/api/metric-mappings/{original.id}",
        json={"measurement_type_code": "product_concentration", "confirm": True},
        headers=keyed({"Authorization": auth}),
    )
    assert answer.status_code == 200, answer.text
    approved = mapping_for(first, heading)
    with SessionLocal() as db:
        seed_metrics(db)
    kept = mapping_for(first, heading)
    assert kept.is_confirmed and kept.measurement_type_id == approved.measurement_type_id
    second = create_run("next assay")
    adopt_default_units({"lysine_conc": STARTER["lysine_conc"]})
    detail = ingest(client, auth, "new.csv", f"Time (h),{heading}\n0,3.2\n1,3.3\n", second)
    assert detail["status"] == "completed", detail
    assert channel_rows(second, heading)[0].value == [3.2, 3.3]
    with SessionLocal() as db:
        metric = db.get_one(MeasurementType, mapping_for(second, heading).measurement_type_id)
        assert metric.species == "l_lysine"


def test_controller_upload_keeps_the_target_apart_from_the_reading(
    requires_postgres, client, monkeypatch, tmp_path
):
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    run = create_run("Continuous reactor")
    headings = {
        "CSTR10.D (1/h)": ("dilution_rate", 0.1),
        "Reactor flow (L/h)": ("reactor_flow", 1.5),
        "Viscosity (mPa.s)": ("broth_viscosity", 2.4),
        "Torque (N.m)": ("stirrer_torque", 0.2),
        "BR01.pH.PV [pH]": ("ph", 6.3),
        "BR01.pH.SP [pH]": ("ph_setpoint", 6.5),
        "Conductivity [mS/cm]": ("conductivity", 3.2),
    }
    adopt_default_units({code: STARTER[code] for code, _ in headings.values()})
    row = ",".join(str(value) for _, value in headings.values())
    text = f"Time (h),{','.join(headings)},Flow (L/h)\n0,{row},4\n"
    detail = ingest(client, auth, "reactor.csv", text, run)
    assert detail["status"] == "completed", detail
    with SessionLocal() as db:
        for heading, (code, value) in headings.items():
            mapping = mapping_for(run, heading)
            assert db.get_one(MeasurementType, mapping.measurement_type_id).code == code
            assert channel_rows(run, heading)[0].value == [value], heading
    flow = mapping_for(run, "Flow (L/h)")
    assert flow.measurement_type_id is None and flow.candidates_json
    assert "reactor_flow" in flow.candidates_json


@pytest.mark.parametrize(("code", "name"), [("lysine", "Lysine"), ("lab_lysine", "Lysine (g/L)")])
def test_new_presets_and_export_aliases_keep_the_labs_exact_names(
    requires_postgres, client, monkeypatch, tmp_path, code, name
):
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    with SessionLocal() as db:
        for metric in db.scalars(
            select(MeasurementType).where(
                MeasurementType.code.in_(
                    ["lysine_conc", "stirrer_torque", "reactor_flow", "conductivity"]
                )
            )
        ):
            db.delete(metric)
        db.commit()
    lysine = create_metric(code, name=name)
    torque = create_metric("lab_torque", name="Torque")
    flow = create_metric("lab_flow", name="Flow")
    conductivity = create_metric("lab_conductivity", name="Conductivity")
    adopt_default_units(
        {code: "g/L", "lab_torque": "N·m", "lab_flow": "L/h", "lab_conductivity": "mS/cm"}
    )
    with SessionLocal() as db:
        seed_metrics(db)
    run = create_run("After upgrade")
    data = "Time (h),Lysine (g/L),Torque (N.m),Flow (L/h),Conductivity (mS/cm)\n0,3.2,0.2,4.5,8.4\n"
    detail = ingest(client, auth, "lab.csv", data, run)
    assert detail["status"] == "completed", detail
    for heading, metric_id, value in [
        ("Lysine (g/L)", lysine, 3.2),
        ("Torque (N.m)", torque, 0.2),
        ("Flow (L/h)", flow, 4.5),
        ("Conductivity (mS/cm)", conductivity, 8.4),
    ]:
        (channel,) = channel_rows(run, heading)
        assert channel.measurement_type_id == metric_id
        assert channel.value == [value]
