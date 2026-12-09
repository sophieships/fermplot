"""Runs seeded through upload and ingestion for the growth suggestion tests."""

from __future__ import annotations

import math
from fractions import Fraction
from uuid import uuid4

from app.db.database import SessionLocal
from app.models.domain import DataSource, MeasurementType, Unit
from tests.unit_resolution_support import (
    adopt_default_units,
    create_run,
    ingest,
    keyed,
    prepare_ingest_env,
)

DCW = "Dry Cell Weight (g/L)"
VCD = "VCD (cells/mL)"
OD = "OD 600 (AU)"
GLUCOSE = "Glucose (g/L)"
TEMPERATURE = "Temperature (°C)"
HOURS = [float(hour) for hour in range(12)]
GROWING = [0.1 * math.exp(0.4 * min(hour, 7)) for hour in HOURS]
FLAT = [1.0] * len(HOURS)


def csv(**columns: list[float]) -> str:
    """Return a time-series file with one column per keyword, sampled at ``HOURS``."""
    rows = zip(HOURS, *columns.values(), strict=True)
    return (
        "\n".join([",".join(["Time (h)", *columns]), *(",".join(map(repr, row)) for row in rows)])
        + "\n"
    )


def prepare(monkeypatch, tmp_path) -> str:
    """Return an API key for a catalogue whose biomass metrics have reviewed units."""
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    adopt_default_units(
        {"dry_cell_weight": "g/L", "viable_cell_density": "cells/mL", "od_600": "AU"}
    )
    return auth


def relate_celsius_to_kelvin() -> None:
    """Make the temperature metric read in degrees Celsius, defined as kelvin less 273.15."""
    with SessionLocal() as db:
        kelvin = Unit(id=uuid4(), symbol="K", name="kelvin", unit_type="temperature")
        db.add(kelvin)
        db.flush()
        celsius = db.query(Unit).filter(Unit.symbol == "C").one()
        celsius.base_unit_id = kelvin.id
        celsius.set_conversion_factor(Fraction(1))
        celsius.set_conversion_offset(Fraction(5463, 20))
        db.commit()
    adopt_default_units({"temperature": "C"})


def seed_run(client, auth: str, *files: str) -> str:
    """Create a run and ingest each file into it as its own data source."""
    run_id = create_run("Growth suggestion")
    for index, content in enumerate(files):
        detail = ingest(client, auth, f"growth-{index}.csv", content, run_id)
        assert detail["status"] == "completed", detail
    return run_id


def record_assay(
    client, auth: str, run_id: str, *, sample_time: dict[str, float | str], **result: float | str
) -> dict:
    """Record a manual sample and assay through the run API."""
    headers = {"Authorization": auth}
    sample = client.post(
        f"/api/runs/{run_id}/samples",
        headers=keyed(headers),
        json={"sample_code": "Growth sample", **sample_time},
    )
    assert sample.status_code == 201, sample.text
    sample_id = sample.json()["result"]["id"]
    assay = client.post(
        f"/api/samples/{sample_id}/assay-results", headers=keyed(headers), json=result
    )
    assert assay.status_code == 201, assay.text
    return assay.json()["result"]


def source_id(run_id: str) -> str:
    with SessionLocal() as db:
        return str(db.query(DataSource.id).filter(DataSource.run_id == run_id).one()[0])


def metric_id(code: str) -> str:
    with SessionLocal() as db:
        return str(db.query(MeasurementType.id).filter(MeasurementType.code == code).scalar())


def suggestion(client, auth: str, run_id: str, **params: str):
    return client.get(
        f"/api/runs/{run_id}/growth-suggestion", params=params, headers={"Authorization": auth}
    )
