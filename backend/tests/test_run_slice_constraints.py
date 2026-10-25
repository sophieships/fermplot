"""Database constraints the run slice adds: the run lifecycle and the curated value condition."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.db.database import SessionLocal
from app.models.domain import Measurement, MeasurementType
from tests.unit_resolution_support import (
    INGEST_WORKSPACE_ID,
    authorize_ingest_api_key,
    create_run,
    prepare_catalog,
)

pytestmark = pytest.mark.integration

API_KEY = "run-constraints"


def test_the_database_refuses_a_status_outside_the_run_lifecycle(requires_postgres, monkeypatch):
    authorize_ingest_api_key(monkeypatch, API_KEY)
    run_id = create_run("status check")
    with SessionLocal() as db, pytest.raises(IntegrityError):
        db.execute(text("UPDATE runs SET status = 'bogus' WHERE id = :id"), {"id": run_id})
        db.flush()


@pytest.mark.parametrize(
    ("value", "condition"),
    [(float("nan"), "finite"), (1.5, "blank"), (float("nan"), None)],
    ids=["nan-called-finite", "value-called-blank", "default-condition-on-nan"],
)
def test_the_database_pairs_the_curated_condition_with_the_value(
    requires_postgres, monkeypatch, value, condition
):
    authorize_ingest_api_key(monkeypatch, API_KEY)
    prepare_catalog()
    run_id = create_run("condition check")
    with SessionLocal() as db:
        metric_id = db.query(MeasurementType.id).order_by(MeasurementType.code).limit(1).scalar()
        row = Measurement(
            workspace_id=INGEST_WORKSPACE_ID,
            run_id=run_id,
            measurement_type_id=metric_id,
            measurement_type_version=1,
            time_hours=1.0,
            quality="good",
            value_numeric=value,
            **({} if condition is None else {"value_condition": condition}),
        )
        db.add(row)
        with pytest.raises(IntegrityError):
            db.flush()
