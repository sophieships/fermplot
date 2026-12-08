"""Author and read stored balance definitions through the response API."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import WORKSPACE_ADMIN_USER_ID
from app.models.domain import (
    AnalysisResult,
    AnalysisRun,
    ExperimentCompletionScalarPin,
    ExperimentCompletionSnapshot,
    ExperimentResponseSpecMetric,
    ExperimentResponseSpecVersion,
    MeasurementType,
    ScientificInputManifest,
    Species,
    Unit,
)
from app.schemas.experiment_responses import RESPONSE_SPEC
from tests.balance_response_fixtures import balance_spec as _spec
from tests.response_fixtures import (
    _experiment_with_runs,
    _put_responses,
    _versions,
    publish_next_response,
)
from tests.response_fixtures import (
    _spec as scalar_spec,
)
from tests.response_fixtures import responses as responses
from tests.response_fixtures import retained_study as retained_study
from tests.test_response_refresh import _refresh

pytestmark = pytest.mark.integration


def _input(metric):
    return {"metric_id": str(metric), "source_kind": "assay_results"}


@pytest.fixture
def balance_study(responses):
    client, engine, actor, catalogue = responses
    experiment, runs, _ = _experiment_with_runs(client, engine, runs=1)
    with Session(engine) as db:
        unit = db.scalar(select(Unit.id).where(Unit.symbol == "g/L"))
        db.add(Species(code="unknown_material", name="Unknown material"))
        db.flush()
        for kind, species in (
            ("product", "ethanol"),
            ("substrate", "glucose"),
            ("unknown", "unknown_material"),
        ):
            metric = MeasurementType(
                id=uuid4(),
                code=f"test_{kind}",
                name=f"Test {kind}",
                default_unit_id=unit,
                quantity_kind="concentration",
                species=species,
            )
            db.add(metric)
            catalogue[kind] = metric.id
        db.commit()
    return client, engine, actor, experiment, runs, catalogue


def _write(client, experiment, spec, **fields):
    return _put_responses(
        client,
        experiment,
        {
            "responses": [
                {"label": "Balance", "position": 1, "is_primary": True, "spec": spec, **fields}
            ]
        },
    )


@pytest.mark.core
def test_net_formation_stores_grams_and_reuses_the_version_after_a_redump(balance_study):
    client, engine, _, experiment, _, metrics = balance_study
    first = _write(client, experiment, _spec("net_formation:v1", concentration=metrics["product"]))
    assert first.status_code == 200, first.text
    row = _versions(client, experiment)["Balance"]
    version = row["active_spec"]
    assert version["metric_id"] is None and version["output_dimensionless"] is False
    assert version["inputs"] == [
        {"input_key": "concentration", "metric_id": str(metrics["product"])}
    ]
    with Session(engine) as db:
        assert db.get_one(Unit, UUID(version["output_unit_id"])).symbol == "g"
    redumped = RESPONSE_SPEC.validate_python(version["spec"]).model_dump(mode="json")
    repeated = _write(client, experiment, redumped, id=row["id"])
    assert repeated.status_code == 200, repeated.text
    after = _versions(client, experiment)["Balance"]["active_spec"]
    assert (after["id"], after["version"], after["spec_digest"]) == (
        version["id"],
        1,
        version["spec_digest"],
    )


def test_yield_pins_both_inputs_and_stores_a_dimensionless_identity(balance_study):
    client, engine, _, experiment, _, metrics = balance_study
    written = _write(
        client,
        experiment,
        _spec(
            "yield:v1",
            formed_concentration=metrics["product"],
            consumed_concentration=metrics["substrate"],
        ),
    )
    assert written.status_code == 200, written.text
    version = _versions(client, experiment)["Balance"]["active_spec"]
    assert (
        version["output_unit_id"],
        version["output_dimensionless"],
        version["output_basis"],
    ) == (None, True, "g/g")
    with Session(engine) as db:
        pins = db.execute(
            select(
                ExperimentResponseSpecMetric.input_key, ExperimentResponseSpecMetric.metric_id
            ).where(ExperimentResponseSpecMetric.spec_version_id == UUID(version["id"]))
        ).all()
    assert {key: metric for key, metric in pins} == {
        "formed_concentration": metrics["product"],
        "consumed_concentration": metrics["substrate"],
    }


@pytest.mark.parametrize(
    ("role", "metric", "code"),
    [
        ("volume", "product", "volume_from_run"),
        ("concentration", "metric_id", "balance_role_invalid"),
    ],
)
def test_authoring_refuses_a_volume_role_or_an_unfitting_quantity_kind(
    balance_study, role, metric, code
):
    client, _, _, experiment, _, metrics = balance_study
    roles = {"concentration": metrics["product"], role: metrics[metric]}
    refused = _write(client, experiment, _spec("net_formation:v1", **roles))
    assert refused.status_code == 422, refused.text
    issue = refused.json()["detail"]["errors"][0]
    assert (issue["pointer"], issue["code"]) == (f"/responses/0/spec/inputs/{role}", code)


@pytest.mark.parametrize("source", ["controller", "reconstructed"])
def test_mass_closure_authoring_refuses_a_ledger_derived_volume(balance_study, source):
    client, engine, _, experiment, _, _ = balance_study
    with Session(engine) as db:
        volume = db.scalar(
            select(MeasurementType.id).where(MeasurementType.code == "vessel_volume")
        )
    spec = _spec("mass_closure:v1", volume=volume)
    spec["inputs"]["volume"]["source_kind"] = "measurements"
    spec["calculation"]["parameters"]["volume_source"] = source

    refused = _write(client, experiment, spec)
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["errors"] == [
        {
            "pointer": "/responses/0/spec/calculation/parameters/volume_source",
            "code": "end_mass_not_independent",
        }
    ]


def test_closure_refuses_a_species_without_a_formula(balance_study):
    client, _, _, experiment, _, metrics = balance_study
    spec = _spec("closure:v1")
    spec["calculation"]["parameters"]["element"] = "carbon"
    spec["species"] = [{"inputs": {"concentration": _input(metrics["unknown"])}}]
    refused = _write(client, experiment, spec)
    assert refused.status_code == 422, refused.text
    issue = refused.json()["detail"]["errors"][0]
    assert issue["message"] == "species unknown_material has no formula"


def test_closure_authoring_refuses_a_gas_rate_without_a_conversion(balance_study):
    client, engine, _, experiment, _, metrics = balance_study
    with Session(engine) as db, db.begin():
        registered = {
            metric.code: metric
            for metric in db.scalars(
                select(MeasurementType).where(MeasurementType.code.in_(("our", "cer")))
            )
        }
        registered["our"].default_unit_id = db.scalar(select(Unit.id).where(Unit.symbol == "g"))
        registered["cer"].default_unit_id = db.scalar(
            select(Unit.id).where(Unit.symbol == "mmol/L*hr")
        )
        rates = {
            code: {"metric_id": str(metric.id), "source_kind": "measurements"}
            for code, metric in registered.items()
        }
    spec = _spec("closure:v1")
    spec["calculation"]["parameters"]["element"] = "carbon"
    spec["species"] = [{"inputs": {"concentration": _input(metrics["substrate"])}}]
    spec["gas"] = {
        "form": "rates",
        "oxygen_uptake": {"rate": rates["our"], "sign": "as_named", "divided_by": {"constant": 1}},
        "carbon_dioxide_release": {
            "rate": rates["cer"],
            "sign": "as_named",
            "divided_by": {"constant": 1},
        },
    }

    refused = _write(client, experiment, spec)

    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["errors"] == [
        {
            "pointer": "/responses/0/spec/gas.oxygen_uptake.rate",
            "code": "balance_role_invalid",
            "message": "needs a unit convertible to mol/(L·h), found 'g'",
        }
    ]


@pytest.mark.parametrize("balance", [False, True])
def test_invalid_metric_id_names_the_authored_field(balance_study, balance):
    client, _, _, experiment, _, metrics = balance_study
    if balance:
        spec = _spec("net_formation:v1", concentration="invalid")
        pointer = "/responses/0/spec/inputs/concentration/metric_id"
    else:
        spec = scalar_spec({**metrics, "metric_id": "invalid"})
        pointer = "/responses/0/spec/input/metric_id"
    rejected = _write(client, experiment, spec)
    assert rejected.status_code == 422, rejected.text
    issue = rejected.json()["detail"]["errors"][0]
    assert (issue["pointer"], issue["code"]) == (pointer, "uuid_parsing")


@pytest.mark.parametrize("version", ["1", 3, None])
def test_invalid_or_missing_spec_version_names_schema_version(balance_study, version):
    client, _, _, experiment, _, metrics = balance_study
    if version == "1":
        spec = {**scalar_spec(metrics), "schema_version": version}
    else:
        spec = _spec("net_formation:v1", concentration=metrics["product"])
        if version is None:
            del spec["schema_version"]
        else:
            spec["schema_version"] = version
    rejected = _write(client, experiment, spec)
    assert rejected.status_code == 422, rejected.text
    issue = rejected.json()["detail"]["errors"][0]
    assert (issue["pointer"], issue["code"]) == (
        "/responses/0/spec/schema_version",
        "invalid_schema_version",
    )


def test_metric_deactivation_preserves_balance_and_scalar_definitions(balance_study, api_client):
    client, _, actor, experiment, _, metrics = balance_study
    written = _write(
        client, experiment, _spec("net_formation:v1", concentration=metrics["product"])
    )
    assert written.status_code == 200, written.text
    scalar = scalar_spec({**metrics, "metric_id": metrics["substrate"]})
    written = _write(client, experiment, scalar, label="Scalar", position=2, is_primary=False)
    assert written.status_code == 200, written.text
    before = _versions(client, experiment)
    admin = api_client(
        principal=actor.model_copy(
            update={"id": WORKSPACE_ADMIN_USER_ID, "platform_roles": ["admin"]}
        )
    )
    for code in ("test_substrate", "test_product"):
        path = f"/api/metrics/{code}"
        deactivated = admin.delete(path)
        assert deactivated.status_code == 204, deactivated.text
        assert deactivated.content == b""
        metric = client.get(path)
        assert metric.status_code == 200, metric.text
        assert metric.json()["is_active"] is False
    api_client(principal=actor, client=client)
    assert _versions(client, experiment) == before


def test_balance_refresh_requires_an_active_plan(balance_study):
    client, _, _, experiment, runs, metrics = balance_study
    written = _write(
        client, experiment, _spec("net_formation:v1", concentration=metrics["product"])
    )
    assert written.status_code == 200, written.text
    version = _versions(client, experiment)["Balance"]["active_spec"]["id"]
    response = _refresh(client, experiment, runs, version)
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "pilot_plan_inactive"


def test_metric_pins_reject_changes_and_hard_deletes(balance_study):
    client, engine, _, experiment, _, metrics = balance_study
    written = _write(
        client, experiment, _spec("net_formation:v1", concentration=metrics["product"])
    )
    assert written.status_code == 200, written.text
    version = UUID(_versions(client, experiment)["Balance"]["active_spec"]["id"])
    with Session(engine) as db:
        with (
            pytest.raises(IntegrityError, match="rows are immutable|metrics are immutable"),
            db.begin_nested(),
        ):
            db.execute(
                text("DELETE FROM experiment_response_spec_metrics WHERE spec_version_id=:id"),
                {"id": version},
            )
        with (
            pytest.raises(IntegrityError, match="response_spec_metric_metric_fkey"),
            db.begin_nested(),
        ):
            db.execute(
                text("DELETE FROM measurement_types WHERE id=:id"), {"id": metrics["product"]}
            )


def test_completion_pin_accepts_an_independently_dumped_balance_definition(balance_study):
    client, engine, actor, experiment, (run,), metrics = balance_study
    spec = _spec("net_formation:v1", concentration=metrics["product"])
    written = _write(client, experiment, spec)
    assert written.status_code == 200, written.text
    active = _versions(client, experiment)["Balance"]["active_spec"]
    receipt = written.json()["result"]
    with Session(engine) as db:
        version = db.get_one(ExperimentResponseSpecVersion, UUID(active["id"]))
        manifest = ScientificInputManifest(
            id=uuid4(),
            workspace_id=version.workspace_id,
            run_id=run,
            schema_version=1,
            context={},
            root_sha256="b" * 64,
            observed_count=0,
            chunk_count=0,
            chunk_bytes=0,
            source_count=0,
        )
        db.add(manifest)
        db.flush()
        execution = AnalysisRun(
            id=uuid4(),
            workspace_id=version.workspace_id,
            run_id=run,
            input_manifest_id=manifest.id,
            analysis_type="scientific_scalar",
            method_version="net_formation:v1",
            parameters=RESPONSE_SPEC.validate_python(spec).model_dump(mode="json"),
        )
        result = AnalysisResult(
            id=uuid4(), analysis_run=execution, result_type="scientific_scalar", scalar_outputs={}
        )
        db.add(result)
        db.flush()
        pin = ExperimentCompletionScalarPin(
            snapshot_id=uuid4(),
            experiment_id=experiment,
            workspace_id=version.workspace_id,
            run_id=run,
            response_id=version.response_id,
            spec_version_id=version.id,
            analysis_run_id=execution.id,
            analysis_result_id=result.id,
            input_manifest_id=manifest.id,
        )
        cell = {
            key: str(getattr(pin, key))
            for key in (
                "response_id",
                "spec_version_id",
                "analysis_run_id",
                "analysis_result_id",
                "input_manifest_id",
            )
        }
        snapshot = ExperimentCompletionSnapshot(
            id=pin.snapshot_id,
            experiment_id=experiment,
            workspace_id=version.workspace_id,
            record_revision=int(receipt["record_revision"]),
            context_revision=int(receipt["context_revision"]),
            conclusion="Check stored definition correspondence.",
            change_id=version.change_id,
            receipt_id=UUID(written.headers["Command-Receipt-ID"]),
            actor_principal_id=actor.id,
            actor_name=actor.display_name,
            context_snapshot={},
            digest="c" * 64,
            response_manifest={
                "schema_version": 2,
                "availability": "prepared",
                "matrix": {
                    "experiment_id": str(experiment),
                    "record_revision": receipt["record_revision"],
                    "context_revision": receipt["context_revision"],
                    "cohort_complete": True,
                    "rows": [{"id": str(run), "cells": [cell]}],
                },
            },
        )
        db.add(snapshot)
        db.flush()
        db.add(pin)
        db.commit()
        assert (
            db.get(ExperimentCompletionScalarPin, (pin.snapshot_id, run, pin.response_id))
            is not None
        )


def test_scalar_history_survives_an_active_balance_spec_redump(retained_study):
    study = retained_study
    publish_next_response(study)
    endpoint = f"/api/experiments/{study.experiment_id}/responses/{study.response_id}/history"
    params = {"run_id": str(study.run_id)}
    before = study.client.get(endpoint, params=params)
    assert before.status_code == 200, before.text
    with Session(study.engine) as db:
        metric = db.scalar(select(MeasurementType.id).where(MeasurementType.code == "glucose"))
    spec = RESPONSE_SPEC.validate_python(
        _spec("net_formation:v1", concentration=metric)
    ).model_dump(mode="json")
    written = _write(study.client, study.experiment_id, spec, id=study.response_id)
    assert written.status_code == 200, written.text
    after = study.client.get(endpoint, params=params)
    assert after.status_code == 200, after.text
    entry = after.json()["entries"][0]
    assert "spec_changed" in entry["publication"]["freshness_reasons"]
    assert entry["science"] == before.json()["entries"][0]["science"]
