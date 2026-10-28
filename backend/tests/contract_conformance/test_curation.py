"""Golden-contract coverage for the canonical curation correction API."""

from uuid import uuid4

import pytest
from hypothesis import given
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import DataSource, Measurement, MetricMapping
from tests.artifact_fixtures import build_study
from tests.contract_conformance._harness import (
    authorized_headers,
    cases,
    check_case,
    operations,
    registered,
    settings,
)
from tests.unit_resolution_support import keyed, mapping_for

pytestmark = pytest.mark.integration
OPERATIONS = operations(tag="curation")


@pytest.fixture
def curation_world(series_study, authed_client, tmp_path):
    """Isolate corrections and remaps from the reference study's runs."""
    client = authed_client(series_study)
    target = build_study(
        client, series_study.engine, series_study.actor, series_study.catalogue, tmp_path
    )
    with Session(target.engine) as db:
        measurement_id = db.scalar(select(Measurement.id).where(Measurement.run_id == target.run_ids[0]))
        source = db.scalar(select(DataSource).where(DataSource.run_id == target.run_ids[0]))
        source_id = source.id
        db.add(MetricMapping(
            id=uuid4(), data_source_id=source_id, column_name="fixture_probe",
            measurement_type_id=target.catalogue["metric_id"],
            unit_id=target.catalogue["unit_id"], resolution_method="manual",
            confidence=100.0, is_confirmed=True,
        ))
        db.commit()
    mapping = mapping_for(str(target.run_ids[0]), "fixture_probe")
    headers = authorized_headers(target.actor)
    action = client.post(
        "/api/curation/measurements/deviation-note",
        headers=keyed(headers),
        json={"measurement_ids": [str(measurement_id)], "note": "Conformance seed"},
    )
    assert action.status_code == 200, action.text
    return target, client, dict(
        measurement_id=measurement_id, data_source_id=source_id,
        mapping_id=mapping.id, action_id=action.json()["id"],
    )


@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS])
def test_curation(operation, curation_world, ids):
    study, client, resources = curation_world
    identifiers = ids(study, **resources)
    headers = authorized_headers(study.actor)

    def prepare(case, _client):
        case.headers = keyed(case.headers or {})

    @settings
    @given(case=cases(operation, identifiers, headers=headers))
    def valid(case):
        if isinstance(case.body, dict) and "measurement_ids" in case.body:
            case.body["measurement_ids"] = [str(resources["measurement_id"])]
        check_case(case, client, prepare=prepare)

    @settings
    @given(case=cases(operation, identifiers, missing=True, headers=headers))
    def missing(case):
        check_case(case, client, prepare=prepare)

    @settings
    @given(case=cases(operation, identifiers, invalid_body=True, headers=headers))
    def invalid(case):
        check_case(case, client, invalid_body=True, prepare=prepare)

    valid()
    if operation.path_parameters:
        missing()
    if any(body.is_negatable for body in operation.body):
        invalid()
