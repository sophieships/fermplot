"""The species catalogue keys a metric's species and finds a row by any of its names."""

import pytest
from sqlalchemy import select, text

from app.db.database import SessionLocal
from app.models.domain import Species
from app.services.scientific_catalog import read_catalog_epoch
from app.services.species import name_matches
from tests.factories.catalogue_metrics import create_metric
from tests.factories.platform_admins import commit_platform_admin

pytestmark = pytest.mark.integration


@pytest.fixture
def client(requires_postgres, api_client):
    return api_client(principal=commit_platform_admin("Species Admin"))


def _refused(response, status: int) -> dict:
    assert response.status_code == status, response.text
    return response.json()["detail"]


def test_a_metric_names_only_a_species_the_catalogue_holds(client):
    create_metric("probe_ammonia", quantity_kind="concentration", species="ammonia")

    unknown = client.post(
        "/api/metrics",
        json={"display_name": "Probe xylose", "quantity_kind": "concentration",
              "species": "xylose"},
    )
    unknown_basis = client.put("/api/metrics/probe_ammonia", json={"reported_as": "xylose"})
    same_basis = client.put("/api/metrics/probe_ammonia", json={"reported_as": "ammonia"})
    as_nitrogen = client.put("/api/metrics/probe_ammonia", json={"reported_as": "nitrogen"})

    assert _refused(unknown, 422) == {
        "code": "metric_species_unknown", "field": "species", "species": "xylose"
    }
    assert _refused(unknown_basis, 422) == {
        "code": "metric_species_unknown", "field": "reported_as", "species": "xylose"
    }
    assert _refused(same_basis, 422) == {
        "code": "metric_reported_as_not_allowed", "field": "reported_as"
    }
    assert as_nitrogen.status_code == 200, as_nitrogen.text
    assert (as_nitrogen.json()["species"], as_nitrogen.json()["reported_as"]) == (
        "ammonia", "nitrogen"
    )


@pytest.mark.parametrize("name", ["Dextrose", "glucose, ANHYDROUS", "  D-(+)-Glucose ", "glucose"])
def test_a_code_or_any_name_finds_the_one_row(requires_postgres, name):
    with SessionLocal() as db:
        found = db.scalars(select(Species.code).where(name_matches(name))).all()

    assert found == ["glucose"]


@pytest.mark.parametrize("table", ["species", "species_parts"])
def test_any_sql_write_to_the_species_tables_moves_the_catalogue_epoch(requires_postgres, table):
    with SessionLocal() as db:
        before = read_catalog_epoch(db)
        db.execute(text(f"DELETE FROM {table} WHERE false"))
        assert read_catalog_epoch(db) == before + 1
        db.rollback()
