"""Database constraints the run slice adds: the run lifecycle and the curated value condition."""

import hashlib
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.db.database import SessionLocal
from app.models.domain import Measurement, MeasurementType, Run
from tests.unit_resolution_support import (
    INGEST_WORKSPACE_ID,
    prepare_catalog,
    register_ingest_principal,
)

pytestmark = pytest.mark.integration

API_KEY = "run-constraints"


def _authorize(monkeypatch) -> None:
    monkeypatch.setenv("API_KEY_HASH", hashlib.sha256(API_KEY.encode()).hexdigest())
    register_ingest_principal(API_KEY)


def _create_run(name: str, workspace_id: UUID = INGEST_WORKSPACE_ID) -> UUID:
    with SessionLocal() as db:
        run = Run(workspace_id=workspace_id, name=name, status="completed", timezone="UTC")
        db.add(run)
        db.commit()
        return run.id


def test_the_database_refuses_a_status_outside_the_run_lifecycle(requires_postgres, monkeypatch):
    _authorize(monkeypatch)
    run_id = _create_run("status check")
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
    _authorize(monkeypatch)
    prepare_catalog()
    run_id = _create_run("condition check")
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
