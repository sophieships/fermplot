"""Product alias removal on a populated metric catalog."""

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import AuditLog, MeasurementType, MetricRevision
from app.services.metric_resolver import MetricResolver
from tests.migration_fixtures import migrated_engine as migrated_engine
from tests.migration_fixtures import write_below_head

pytestmark = pytest.mark.integration


def test_upgrade_stops_binding_cumulative_headers_and_records_the_previous_definition(
    guarded_database, migrated_engine
):
    write_below_head(
        guarded_database,
        migrated_engine,
        "pilot_plan_epoch_20261204_01",
        """
        UPDATE measurement_types
        SET alternative_names = '["Product", "cumulative PRODUCT ", "Product (kg)",
                                  "Cumulative product mass", "Broth product mass"]'
        WHERE code = 'product'
        """,
        {},
    )

    with Session(migrated_engine) as db:
        resolver = MetricResolver(db)
        assert resolver.resolve("Cumulative Product Mass (kg)").metric is None
        assert resolver.resolve("Cumulative Product [kg]").metric is None
        for header in ("Product (kg)", "Product Mass in Vessel (kg)", "Broth product mass"):
            metric = resolver.resolve(header).metric
            assert metric is not None and metric.code == "product"

        product = db.scalars(select(MeasurementType).where(MeasurementType.code == "product")).one()
        history = db.scalars(
            select(MetricRevision).where(MetricRevision.measurement_type_id == product.id)
        ).one()
        assert (product.current_version, history.version) == (2, 1)
        previous_aliases = [
            "Product",
            "cumulative PRODUCT ",
            "Product (kg)",
            "Cumulative product mass",
            "Broth product mass",
        ]
        assert history.snapshot["alternative_names"] == previous_aliases

        audit = db.scalars(select(AuditLog).where(AuditLog.target_id == str(product.id))).one()
        assert isinstance(audit.before_json, dict) and isinstance(audit.after_json, dict)
        assert audit.before_json["alternative_names"] == previous_aliases
        assert audit.after_json["alternative_names"] == [
            "Product",
            "Product (kg)",
            "Broth product mass",
        ]
