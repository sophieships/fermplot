"""Database enforcement of response specification pins and units."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.domain import (
    ExperimentResponseSpecMetric,
    ExperimentResponseSpecVersion,
    MeasurementType,
    Workspace,
)
from tests.balance_response_fixtures import balance_spec
from tests.response_fixtures import _experiment_with_runs, _put_responses, _spec, _versions
from tests.response_fixtures import responses as responses

pytestmark = pytest.mark.integration


@pytest.fixture
def stored_definitions(responses):
    client, engine, _, catalogue = responses
    experiment, _, _ = _experiment_with_runs(client, engine, runs=0)
    with Session(engine) as db:
        metric = db.scalar(
            select(MeasurementType.id)
            .where(
                MeasurementType.quantity_kind == "concentration",
                MeasurementType.is_active.is_(True),
            )
            .limit(1)
        )
    written = _put_responses(
        client,
        experiment,
        {
            "responses": [
                {
                    "label": "Net formation",
                    "position": 1,
                    "is_primary": True,
                    "spec": balance_spec("net_formation:v1", concentration=metric),
                },
                {"label": "Titer", "position": 2, "spec": _spec(catalogue)},
            ]
        },
    )
    assert written.status_code == 200, written.text
    return client, engine, experiment, metric, _versions(client, experiment)


def _new_version(db, source, **changes):
    version = ExperimentResponseSpecVersion(
        **{
            "response_id": source.response_id,
            "experiment_id": source.experiment_id,
            "workspace_id": source.workspace_id,
            "version": source.version + 1,
            "spec": source.spec,
            "spec_digest": source.spec_digest,
            "choices": source.choices,
            "method": source.method,
            "metric_id": source.metric_id,
            "output_unit_id": source.output_unit_id,
            "output_dimensionless": source.output_dimensionless,
            "change_id": source.change_id,
            **changes,
        }
    )
    db.add(version)
    db.flush()
    return version


@pytest.mark.parametrize("label", ["Net formation", "Titer"])
def test_pin_insert_rejects_a_committed_balance_or_a_new_scalar(stored_definitions, label):
    _, engine, _, metric, definitions = stored_definitions
    with Session(engine) as db:
        version = db.get_one(
            ExperimentResponseSpecVersion, UUID(definitions[label]["active_spec"]["id"])
        )
        if label == "Titer":
            version = _new_version(db, version)
        db.add(
            ExperimentResponseSpecMetric(
                spec_version_id=version.id,
                workspace_id=version.workspace_id,
                input_key="delivered",
                metric_id=metric,
            )
        )
        with pytest.raises(IntegrityError, match="response specification metrics are immutable"):
            db.flush()


def test_pin_insert_enforces_the_workspace_on_a_new_balance(stored_definitions):
    _, engine, _, metric, definitions = stored_definitions
    with Session(engine) as db:
        original = db.get_one(
            ExperimentResponseSpecVersion, UUID(definitions["Net formation"]["active_spec"]["id"])
        )
        version = _new_version(db, original)
        foreign = Workspace(id=uuid4(), slug="foreign-workspace", name="Foreign workspace")
        db.add(foreign)
        db.flush()
        db.add(
            ExperimentResponseSpecMetric(
                spec_version_id=version.id,
                workspace_id=foreign.id,
                input_key="concentration",
                metric_id=metric,
            )
        )
        with pytest.raises(IntegrityError, match="response_spec_metric_version_fkey"):
            db.flush()


def test_unitless_nondimensionless_output_is_reserved_for_balance_rates(stored_definitions):
    _, engine, _, _, definitions = stored_definitions
    with Session(engine) as db:
        version = db.get_one(
            ExperimentResponseSpecVersion, UUID(definitions["Net formation"]["active_spec"]["id"])
        )
        with (
            pytest.raises(
                IntegrityError, match="chk_experiment_response_spec_versions_output_identity"
            ),
            db.begin_nested(),
        ):
            _new_version(db, version, output_unit_id=None)
        rate = _new_version(
            db,
            version,
            method="growth_rate_on_amounts:v1",
            spec=balance_spec("growth_rate_on_amounts:v1"),
            output_unit_id=None,
        )
        assert rate.output_unit_id is None and rate.output_dimensionless is False
