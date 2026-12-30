"""Golden-contract coverage for the canonical curation correction API."""

from uuid import uuid4

import pytest
from hypothesis import given
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import (
    DataSource,
    MeasurementChannel,
    MeasurementType,
    MetricMapping,
    Unit,
)
from tests.artifact_fixtures import build_study
from tests.contract_conformance._harness import (
    authorized_headers,
    cases,
    check_case,
    missing_refusals,
    operations,
    refusal,
    registered,
    send,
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
        source = db.scalar(select(DataSource).where(DataSource.run_id == target.run_ids[0]))
        source_id = source.id
        channel = db.scalars(
            select(MeasurementChannel).where(MeasurementChannel.data_source_id == source_id)
        ).first()
        point = {
            "data_source_id": str(source_id),
            "column_name": channel.column_name,
            "row_index": channel.row_index[0],
        }
        seen = {
            "measurement_type_id": str(channel.measurement_type_id),
            "unit": db.scalar(select(Unit.symbol).where(Unit.id == channel.unit_id))
            or channel.unit_symbol,
        }
        db.add(
            MetricMapping(
                id=uuid4(),
                data_source_id=source_id,
                column_name="fixture_probe",
                measurement_type_id=target.catalogue["metric_id"],
                unit_id=target.catalogue["unit_id"],
                unit_origin="mapping",
                unit_resolution="resolved",
                resolution_method="manual",
                confidence=100.0,
                is_confirmed=True,
            )
        )
        db.commit()
    mapping = mapping_for(str(target.run_ids[0]), "fixture_probe")
    headers = authorized_headers(target.actor)
    action = client.post(
        "/api/curation/measurements/deviation-note",
        headers=keyed(headers),
        json={"points": [point], "note": "Conformance seed", "change_reason": "data_curation"},
    )
    assert action.status_code == 200, action.text
    return (
        target,
        client,
        dict(
            point=point,
            seen=seen,
            data_source_id=source_id,
            mapping_id=mapping.id,
            action_id=action.json()["id"],
        ),
    )


@pytest.mark.conformance_sweep
@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS])
def test_curation(operation, curation_world, ids):
    study, client, resources = curation_world
    identifiers = ids(study, **resources)
    headers = authorized_headers(study.actor)
    with Session(study.engine) as db:
        metric_codes = set(
            db.scalars(select(MeasurementType.code).where(MeasurementType.is_active))
        )

    def not_found(case, response):
        return _not_found(case, response, identifiers, resources["point"], metric_codes)

    def prepare(case, _client):
        case.headers = keyed(case.headers or {})

    @settings
    @given(case=cases(operation, identifiers, headers=headers))
    def valid(case):
        if isinstance(case.body, dict) and "points" in case.body:
            case.body["points"] = [resources["point"]]
        if isinstance(case.body, dict) and "point" in case.body:
            case.body["point"] = resources["point"]
            case.body.update(resources["seen"])
        check_case(case, client, prepare=prepare, not_found=not_found)

    @settings
    @given(case=cases(operation, identifiers, missing=True, headers=headers))
    def missing(case):
        check_case(case, client, prepare=prepare, not_found=not_found)

    @settings
    @given(case=cases(operation, identifiers, invalid_body=True, headers=headers))
    def invalid(case):
        check_case(case, client, invalid_body=True, prepare=prepare, not_found=not_found)

    valid()
    if operation.path_parameters:
        missing()
    if any(body.is_negatable for body in operation.body):
        invalid()


def _operation(path):
    return next(operation for operation in OPERATIONS if operation.path == path)


def _not_found(case, response, identifiers, point, metric_codes):
    if response.status_code != 404 or response.json() != {"detail": {"code": "not_found"}}:
        return False
    parameters = case.path_parameters or {}
    if any(value == identifiers[name][1] for name, value in parameters.items()):
        return True
    if any(value != identifiers[name][0] for name, value in parameters.items()):
        return False
    if not isinstance(case.body, dict):
        return False
    if "remap" in case.operation.path:
        code = case.body.get("measurement_type_code")
        column = case.body.get("column_name")
        return (isinstance(code, str) and code not in metric_codes) or (
            isinstance(column, str) and column != "fixture_probe"
        )
    selected = case.body.get("points", [case.body.get("point")])
    return isinstance(selected, list) and any(value != point for value in selected)


REASON = {"reason": "0", "change_reason": "data_curation"}


def test_corrections_that_name_a_missing_row_answer_not_found(curation_world):
    study, client, resources = curation_world
    headers = authorized_headers(study.actor)
    rows = {**resources, "run_id": study.run_ids[0]}
    point = {"data_source_id": str(uuid4()), "column_name": "0", "row_index": 0}
    remap = {"measurement_type_code": "0", **REASON}
    edit = {"point": point, "measurement_type_id": str(uuid4()), "unit": None, "value_numeric": 1}
    bodies = {
        "POST /api/curation/actions/{action_id}/reverse": REASON,
        "POST /api/curation/metric-mappings/{mapping_id}/remap": remap,
        "POST /api/curation/data-sources/{data_source_id}/columns/remap-metric": {
            **remap,
            "column_name": "fixture_probe",
        },
        "POST /api/curation/measurements/edit-value": {**edit, **REASON},
        "POST /api/curation/measurements/deviation-note": {
            "points": [point],
            "note": "0",
            **REASON,
        },
        **{
            f"POST /api/curation/measurements/{action}": {"points": [point], **REASON}
            for action in ("mark-invalid", "mark-suspect", "restore-quality")
        },
    }

    answers = missing_refusals(client, headers, OPERATIONS, rows, bodies)
    for key, body in bodies.items():
        if key != "POST /api/curation/actions/{action_id}/reverse":
            answers[key] = refusal(send(client, headers, key, path=rows, body=body))

    assert answers == dict.fromkeys(answers, (404, "not_found"))
