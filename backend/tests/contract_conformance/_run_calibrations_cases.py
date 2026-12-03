"""Missing-run pins and seed requests for run calibration conformance."""

from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType

CALIBRATIONS = "/api/runs/{run_id}/calibrations"
CALIBRATION = CALIBRATIONS + "/{metric_id}"

PINS = [
    {
        "id": "runs-92",
        "method": "GET",
        "path": CALIBRATIONS,
        "query": [],
        "body": None,
        "status": 404,
        "response": {"detail": {"code": "not_found"}},
        "missing": True,
    },
    {
        "id": "runs-93",
        "method": "PUT",
        "path": CALIBRATION,
        "query": [],
        "body": {"g_per_l_per_unit": 0.35, "note": "lab curve"},
        "status": 404,
        "response": {"detail": {"code": "not_found"}},
        "missing": True,
    },
    {
        "id": "runs-94",
        "method": "DELETE",
        "path": CALIBRATION,
        "query": [],
        "body": None,
        "status": 404,
        "response": {"detail": {"code": "not_found"}},
        "missing": True,
    },
]


def optical_density_metric(study):
    with Session(study.engine) as db:
        return db.scalars(select(MeasurementType.id).where(MeasurementType.code == "od_600")).one()


def seed_calibration(client, parameters, headers):
    created = client.put(
        CALIBRATION.format(**parameters),
        headers={**headers, "Idempotency-Key": str(uuid4())},
        json={"g_per_l_per_unit": 0.35, "note": "lab curve"},
    )
    assert created.status_code == 200, created.text
