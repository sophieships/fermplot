"""The species catalogue answers, records and refuses through the API on the real database."""

import pytest
from sqlalchemy import select, text

from app.db.database import SessionLocal
from app.models.domain import AuditLog, SpeciesRevision
from app.services.scientific_catalog import read_catalog_epoch
from tests.factories.catalogue_metrics import create_metric
from tests.factories.platform_admins import commit_platform_admin

pytestmark = pytest.mark.integration

BIOMASS = "CH1.8O0.5N0.2"


@pytest.fixture
def client(requires_postgres, api_client):
    return api_client(principal=commit_platform_admin("Species Admin"))


def _audit() -> list[AuditLog]:
    with SessionLocal() as db:
        return db.scalars(
            select(AuditLog).where(AuditLog.target_type == "species").order_by(AuditLog.id)
        ).all()


def _epoch() -> int:
    with SessionLocal() as db:
        return read_catalog_epoch(db)


def _created(client, **body):
    return client.post("/api/species", json={"name": body["code"].title(), **body})


def _named(client, name: str) -> list[dict]:
    response = client.get("/api/species", params={"name": name})
    assert response.status_code == 200, response.text
    return response.json()["species"]


def _refused(response, status: int) -> dict:
    assert response.status_code == status, response.text
    return response.json()["detail"]


def test_a_metric_names_only_a_species_the_catalogue_holds(client):
    create_metric("probe_ammonia", quantity_kind="concentration", species="ammonia")

    unknown = client.post(
        "/api/metrics",
        json={
            "display_name": "Probe xylose",
            "quantity_kind": "concentration",
            "species": "xylose",
        },
    )
    unknown_basis = client.put("/api/metrics/probe_ammonia", json={"reported_as": "xylose"})
    same_basis = client.put("/api/metrics/probe_ammonia", json={"reported_as": "ammonia"})
    as_nitrogen = client.put("/api/metrics/probe_ammonia", json={"reported_as": "nitrogen"})

    assert _refused(unknown, 422) == {
        "code": "metric_species_unknown",
        "field": "species",
        "species": "xylose",
    }
    assert _refused(unknown_basis, 422) == {
        "code": "metric_species_unknown",
        "field": "reported_as",
        "species": "xylose",
    }
    assert _refused(same_basis, 422) == {
        "code": "metric_reported_as_not_allowed",
        "field": "reported_as",
    }
    assert as_nitrogen.status_code == 200, as_nitrogen.text
    assert (as_nitrogen.json()["species"], as_nitrogen.json()["reported_as"]) == (
        "ammonia",
        "nitrogen",
    )


@pytest.mark.parametrize("name", ["Dextrose", "glucose, ANHYDROUS", "  D-(+)-Glucose ", "glucose"])
def test_a_code_or_any_name_finds_the_one_row(client, name):
    found = client.get("/api/species", params={"name": name})

    assert found.status_code == 200, found.text
    assert [row["code"] for row in found.json()["species"]] == ["glucose"]


@pytest.mark.parametrize("name", ["Hygromycin B", "Nystatin"])
def test_a_reagent_with_two_structure_records_is_one_row(client, name):
    found = client.get("/api/species", params={"name": name})

    assert found.status_code == 200, found.text
    assert found.json()["total"] == 1


def test_a_reagent_that_is_a_mix_of_related_compounds_has_no_formula(client):
    found = client.get("/api/species", params={"name": "Nourseothricin sulfate"}).json()

    assert [
        (row["formula"], row["molar_mass"], row["inchikey"], row["pubchem_cid"], row["gives"])
        for row in found["species"]
    ] == [(None, None, None, None, [])]


@pytest.mark.parametrize("name", ["Bacitracin", "Neomycin sulfate"])
def test_an_antibiotic_sold_as_a_mix_of_related_compounds_has_no_formula(client, name):
    found = client.get("/api/species", params={"name": name}).json()

    assert [(row["formula"], row["inchikey"], row["gives"]) for row in found["species"]] == [
        (None, None, [])
    ]


def test_a_row_reads_its_numbers_from_its_formula_and_its_parts(client):
    [glucose] = _named(client, "glucose")
    [biomass] = _named(client, "biomass")
    [salt] = _named(client, "magnesium_sulfate_heptahydrate")
    [material] = _named(client, "amino_acids")

    assert glucose["molar_mass"] == pytest.approx(180.156, abs=1e-3)
    assert glucose["degree_of_reduction"] == pytest.approx(24)
    assert biomass["formula_kind"] == "empirical"
    assert biomass["molar_mass"] == pytest.approx(25.858, abs=5e-4)
    assert {part["species"]: part["moles"] for part in salt["gives"]} == {
        "magnesium": 1,
        "sulfate": 1,
        "water": 7,
    }
    assert sum(part["grams_per_gram"] for part in salt["gives"]) == pytest.approx(1)
    assert (material["formula"], material["molar_mass"], material["gives"]) == (None, None, [])


def test_a_published_biomass_species_reads_with_its_citation(client):
    code = "biomass_ecoli_mg1655_glucose_limited"
    [row] = _named(client, code)
    [default] = _named(client, "biomass")
    single = client.patch(f"/api/species/{code}", json={"name": row["name"]})

    citation = row["citation"]
    assert citation["doi"] == "10.1099/mic.0.000118"
    assert citation["organism_code"] == "escherichia_coli"
    assert citation["strain"] == "K-12 MG1655"
    assert (
        citation["conditions"]
        == "aerobic chemostat, glucose minimal medium, glucose-limited, D 0.30 h-1"
    )
    assert citation["elements_supported"] == ["carbon", "nitrogen", "electrons"]
    assert citation["ash_basis"] == "residual"
    assert citation["oxygen_basis"] == "measured"
    assert default["citation"] is None
    assert single.status_code == 200, single.text
    assert single.json()["citation"]["doi"] == "10.1099/mic.0.000118"


@pytest.mark.parametrize(
    ("formula", "kind", "grams_per_mole", "token"),
    [
        (BIOMASS, "empirical", 24.626, None),
        (BIOMASS, "molecular", None, "0"),
        ("C2H3.5O", "molecular", 107.041, None),
        ("C2H3.5O", "empirical", None, "C2"),
        ("C6H12Q6", "molecular", None, "Q"),
    ],
    ids=["empirical_biomass", "molecular_biomass", "hydrate_dot", "two_carbons", "unknown_element"],
)
def test_a_formula_is_read_with_its_stored_kind(client, formula, kind, grams_per_mole, token):
    response = _created(client, code="probe_formula", formula=formula, formula_kind=kind)

    if token is None:
        assert response.status_code == 201, response.text
        assert response.json()["molar_mass"] == pytest.approx(grams_per_mole, abs=5e-4)
        return
    detail = _refused(response, 422)
    assert (detail["code"], detail["formula"]) == ("species_formula_invalid", formula)
    assert detail["token"] == token
    assert _audit() == []


@pytest.mark.parametrize(
    ("body", "detail"),
    [
        (
            {"formula": "C6H12O6", "formula_kind": "molecular", "ash_fraction": 0.05},
            {"code": "species_ash_fraction_not_allowed"},
        ),
        (
            {
                "formula": "C6H12O6",
                "formula_kind": "molecular",
                "carbon_fraction": 0.4,
                "fraction_source": "Vendor analysis",
            },
            {"code": "species_formula_with_fractions"},
        ),
        ({"nitrogen_fraction": 0.11}, {"code": "species_fraction_source_mismatch"}),
        (
            {"carbon_fraction": 0.6, "nitrogen_fraction": 0.5, "fraction_source": "Lot 7"},
            {"code": "species_fractions_above_one"},
        ),
        ({"charge": 1}, {"code": "species_charge_without_formula"}),
        ({"gives": [{"species": "water", "moles": 1}]}, {"code": "species_parts_without_formula"}),
        (
            {
                "formula": "H2O",
                "formula_kind": "molecular",
                "gives": [{"species": "probe_part", "moles": 1}],
            },
            {"code": "species_part_is_itself", "part": "probe_part"},
        ),
        (
            {
                "formula": "NaCl",
                "formula_kind": "molecular",
                "gives": [{"species": "no_such_part", "moles": 1}],
            },
            {"code": "species_part_unknown", "part": "no_such_part"},
        ),
        (
            {
                "formula": "NaCl",
                "formula_kind": "molecular",
                "gives": [{"species": "amino_acids", "moles": 1}],
            },
            {"code": "species_part_without_formula", "part": "amino_acids"},
        ),
    ],
    ids=[
        "ash_on_molecular",
        "formula_and_fractions",
        "fraction_without_source",
        "fractions_above_one",
        "charge_without_formula",
        "parts_without_formula",
        "part_is_itself",
        "part_unknown",
        "part_without_formula",
    ],
)
def test_a_row_the_catalogue_rules_refuse_is_a_422(client, body, detail):
    response = _created(client, code="probe_part", **body)

    assert _refused(response, 422) == detail
    assert _named(client, "probe_part") == []


def test_a_part_the_ingredient_cannot_hold_is_refused_with_the_reason(client):
    response = _created(
        client,
        code="probe_salt",
        formula="NaCl",
        formula_kind="molecular",
        gives=[{"species": "sodium", "moles": 2}],
    )

    detail = _refused(response, 422)
    assert (detail["code"], detail["part"]) == ("species_part_exceeds_ingredient", "sodium")
    assert detail["message"]


def test_a_body_outside_the_schema_is_refused_before_any_rule(client):
    for body in (
        {"ash_fraction": 1.0},
        {"ash_fraction": -0.01},
        {"ash_fraction": "0.05"},
        {"carbon_fraction": 1.5},
        {"charge": 1.0},
        {"pubchem_cid": "5793"},
        {"inchikey": "not-a-key"},
        {"formula_kind": None},
        {"gives": [{"species": "water", "moles": 0}]},
        {"gives": [{"species": "water", "moles": 1}, {"species": "water", "moles": 2}]},
        {"used_by_cells": "maybe"},
        {"code": "Probe-Row"},
        {"molar_mass": 180.16},
    ):
        response = client.post(
            "/api/species",
            json={
                "code": "probe_row",
                "name": "Probe row",
                "formula": BIOMASS,
                "formula_kind": "empirical",
                **body,
            },
        )

        assert response.status_code == 422, (body, response.text)
        assert _audit() == [], body


@pytest.mark.parametrize(
    ("method", "path", "body", "detail"),
    [
        (
            "post",
            "/api/species",
            {"code": "glucose", "name": "Probe"},
            {"code": "species_code_taken", "species": "glucose"},
        ),
        (
            "post",
            "/api/species",
            {"code": "probe_sugar", "name": "DEXTROSE"},
            {"code": "species_name_taken", "name": "DEXTROSE"},
        ),
        (
            "post",
            "/api/species",
            {"code": "probe_sugar", "name": "Probe", "alternative_names": ["Probe", "Ethanol"]},
            {"code": "species_name_taken", "name": "Ethanol"},
        ),
        (
            "post",
            "/api/species",
            {"code": "probe_sugar", "name": "Probe", "inchikey": "WQZGKKKJIJFFOK-GASJEMHNSA-N"},
            {"code": "species_inchikey_taken", "inchikey": "WQZGKKKJIJFFOK-GASJEMHNSA-N"},
        ),
        (
            "post",
            "/api/species",
            {"code": "probe_sugar", "name": "Probe", "pubchem_cid": 5793},
            {"code": "species_pubchem_cid_taken", "pubchem_cid": 5793},
        ),
        (
            "patch",
            "/api/species/lactose",
            {"alternative_names": ["Glc"]},
            {"code": "species_name_taken", "name": "Glc"},
        ),
        (
            "patch",
            "/api/species/water",
            {"formula": None, "formula_kind": None},
            {
                "code": "species_formula_in_use",
                "species": "water",
                "dependent": "aluminum_chloride_hexahydrate",
            },
        ),
        (
            "patch",
            "/api/species/sulfate",
            {"formula": "O4S2", "formula_kind": "molecular"},
            {
                "code": "species_formula_in_use",
                "species": "sulfate",
                "dependent": "aluminum_potassium_sulfate_dodecahydrate",
            },
        ),
    ],
    ids=[
        "code",
        "name",
        "alternative_name",
        "inchikey",
        "pubchem_cid",
        "rename",
        "formula_removed",
        "formula_too_big",
    ],
)
def test_a_clash_is_a_409_with_the_clashing_value(client, method, path, body, detail):
    response = client.request(method.upper(), path, json=body)

    assert _refused(response, 409) == detail
    assert _audit() == []


def test_a_clash_on_one_name_holds_beside_a_second_name_that_differs_only_in_the_database(client):
    held = client.post(
        "/api/species",
        json={"code": "probe_first", "name": "Probe first", "alternative_names": ["ασ"]},
    )
    assert held.status_code == 201, held.text

    response = client.post(
        "/api/species",
        json={"code": "probe_second", "name": "ΑΣ", "alternative_names": ["ας"]},
    )

    assert _refused(response, 409) == {"code": "species_name_taken", "name": "ΑΣ"}


@pytest.mark.parametrize(
    ("code", "body", "detail"),
    [
        (
            "water",
            {"formula": "H4O2", "formula_kind": "molecular"},
            {"species": "aluminum_chloride_hexahydrate", "element": "H"},
        ),
        (
            "glucose",
            {"formula": "C6H10O5", "formula_kind": "molecular"},
            {"species": "d_glucose_monohydrate", "element": "H"},
        ),
        ("ammonium", {"charge": 0}, {"species": "ammonium_acetate", "element": "charge"}),
    ],
    ids=["water_doubled", "glucose_anhydro", "ammonium_neutral"],
)
def test_an_edit_that_leaves_a_row_unequal_to_its_parts_is_refused(client, code, body, detail):
    before = _named(client, code)
    response = client.patch(f"/api/species/{code}", json=body)

    assert _refused(response, 422) == {"code": "species_parts_unbalanced", **detail}
    assert _named(client, code) == before
    assert _audit() == []


@pytest.mark.parametrize(
    ("body", "element"),
    [
        ({"gives": [{"species": "sodium", "moles": 1}]}, "Cl"),
        (
            {
                "charge": 1,
                "gives": [{"species": "sodium", "moles": 1}, {"species": "chloride", "moles": 1}],
            },
            "charge",
        ),
    ],
    ids=["part_missing", "charge"],
)
def test_a_row_whose_parts_do_not_add_up_to_it_is_refused(client, body, element):
    response = _created(client, code="probe_salt", formula="ClNa", formula_kind="molecular", **body)

    assert _refused(response, 422) == {
        "code": "species_parts_unbalanced",
        "species": "probe_salt",
        "element": element,
    }
    assert _named(client, "probe_salt") == []


def test_a_species_write_moves_the_catalogue_epoch_and_a_no_op_does_not(client):
    start = _epoch()
    created = _created(client, code="probe_epoch", formula="C5H10O5", formula_kind="molecular")
    after_create = _epoch()
    xylitol = {"formula": "C5H12O5", "formula_kind": "molecular"}
    edited = client.patch("/api/species/probe_epoch", json=xylitol)
    after_edit = _epoch()
    unchanged = client.patch("/api/species/probe_epoch", json=xylitol)

    assert (created.status_code, edited.status_code, unchanged.status_code) == (201, 200, 200)
    assert start < after_create < after_edit == _epoch()


@pytest.mark.parametrize("table", ["species", "species_parts"])
def test_any_sql_write_to_the_species_tables_moves_the_catalogue_epoch(requires_postgres, table):
    with SessionLocal() as db:
        before = read_catalog_epoch(db)
        db.execute(text(f"DELETE FROM {table} WHERE false"))
        assert read_catalog_epoch(db) == before + 1
        db.rollback()


def test_an_edit_records_a_revision_and_an_audit_row_and_a_no_op_records_neither(client):
    created = _created(
        client,
        code="probe_sugar",
        name="Probe sugar",
        formula="C6H14O7",
        formula_kind="molecular",
        alternative_names=["  Probe pentose "],
    )
    edited = client.patch(
        "/api/species/probe_sugar",
        json={
            "name": "Probe xylose",
            "used_by_cells": "yes",
            "gives": [{"species": "glucose", "moles": 1}, {"species": "water", "moles": 1}],
        },
    )
    unchanged = client.patch("/api/species/probe_sugar", json={"name": "Probe xylose"})

    assert created.status_code == 201, created.text
    assert created.json()["alternative_names"] == ["Probe pentose"]
    assert edited.status_code == 200, edited.text
    assert (edited.json()["version"], edited.json()["used_by_cells"]) == (2, "yes")
    assert [part["species"] for part in edited.json()["gives"]] == ["glucose", "water"]
    assert unchanged.json()["version"] == 2
    rows = _audit()
    assert [(row.action, row.target_id, row.workspace_id) for row in rows] == [
        ("create", "probe_sugar", None),
        ("update", "probe_sugar", None),
    ]
    assert rows[1].before_json["name"] == "Probe sugar"
    assert rows[1].after_json["gives"] == [
        {"species": "glucose", "moles": 1.0},
        {"species": "water", "moles": 1.0},
    ]
    with SessionLocal() as db:
        revisions = db.scalars(
            select(SpeciesRevision).where(SpeciesRevision.species_code == "probe_sugar")
        ).all()
    assert [(revision.version, revision.snapshot["name"]) for revision in revisions] == [
        (1, "Probe sugar")
    ]


def test_a_workspace_admin_who_is_not_a_platform_admin_is_refused(
    requires_postgres, api_client, principal_factory
):
    client = api_client(principal=principal_factory("admin", principal_type="user", roles=[]))

    created = _created(client, code="probe_row")
    renamed = client.patch("/api/species/glucose", json={"name": "Grape sugar"})
    listed = client.get("/api/species", params={"search": "gluc"})

    for response in (created, renamed):
        assert (response.status_code, response.json()) == (
            403,
            {"detail": {"code": "platform_admin_required"}},
        )
    assert listed.status_code == 200, listed.text
    assert _audit() == []
