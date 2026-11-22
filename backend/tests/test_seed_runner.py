"""The metric seed inserts the missing seeded metrics and never changes an existing one."""

import pytest
from click.testing import CliRunner
from sqlalchemy import select, text

from app.db.database import SessionLocal
from app.db.seeds.metrics import get_metrics
from app.db.seeds.runner import cli, seed_metrics
from app.models.domain import MeasurementType
from tests.factories.catalogue_metrics import catalog_state
from tests.factories.platform_admins import commit_platform_admin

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


def test_a_dry_run_writes_nothing(requires_postgres):
    _empty_the_metric_catalog()

    _seed(dry_run=True)

    assert catalog_state().metrics == {}


def test_the_metrics_command_seeds_an_empty_catalog(requires_postgres):
    _empty_the_metric_catalog()

    result = CliRunner().invoke(cli, ["metrics"])

    assert result.exit_code == 0, result.output
    assert set(catalog_state().metrics) == {metric["code"] for metric in get_metrics()}
