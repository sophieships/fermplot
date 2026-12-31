"""Harvest and titer basis behaviour through response authoring and retained execution."""

from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models.domain import DataSource, MeasurementType, Run, RunEvent, Unit, UnitAlias
from app.schemas.catalogue_readiness import PilotMetricApproval
from app.schemas.scientific_specs import ScientificSpecV1
from app.services.acquisitions import ensure_source_segment
from app.services.pilot_catalogue_plans import register_pilot_plan
from app.services.sample_writes import create_assay_result, create_sample
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.system_recompute import check_recompute
from app.services.unit_resolution import load_unit_resolver
from tests.factories.catalogue_metrics import approve_copper
from tests.response_fixtures import (
    _activate_plan,
    _experiment_with_runs,
    _put_responses,
    _recompute,
    _versions,
    claim_response,
    publish_claimed_response,
)
from tests.response_fixtures import responses as responses
from tests.retained_execution_fixtures import prepare, publish, refresh_fixture_plan
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.retained_replay import replay_retained_scalar

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("copper_uses_new_unit", [False, True])
def test_mass_fraction_plan_stales_when_its_output_conversion_changes(
    responses, api_client, copper_uses_new_unit
):
    client, engine, actor, _ = responses
    with Session(engine) as db, db.begin():
        metric = db.scalars(
            select(MeasurementType).where(MeasurementType.code == "product_mass_fraction")
        ).one()
        metric.is_reviewed = True
        catalogue = {"metric_id": metric.id, "unit_id": metric.default_unit_id}
        output_id = db.scalars(select(Unit.id).where(Unit.symbol == "mg/L")).one()
    _activate_plan(engine, catalogue)
    experiment, runs, _ = _experiment_with_runs(client, engine, runs=1)
    spec = {
        "input": {
            "metric_id": str(catalogue["metric_id"]),
            "source_kind": "assay_results",
            "titer_basis": "mass_fraction",
            "density_kg_per_l": 1.04,
        },
        "calculation": {"method": "max:v1"},
        "output": {"unit_id": str(output_id)},
    }
    written = _put_responses(
        client,
        experiment,
        {"responses": [{"label": "Titer", "position": 1, "is_primary": True, "spec": spec}]},
    )
    assert written.status_code == 200, written.text
    version = _versions(client, experiment)["Titer"]["active_spec"]["id"]
    selection = {"run_ids": [str(runs[0])], "spec_version_ids": [version]}

    with Session(engine) as db, db.begin():
        kg = db.scalars(select(Unit.id).where(Unit.symbol == "kg")).one()
        db.add(UnitAlias(unit_id=kg, alias="kilograms-test"))
        micro = Unit(
            symbol="ug/L",
            name="Micrograms per litre",
            unit_type="concentration",
            base_unit_id=db.scalar(select(Unit.id).where(Unit.symbol == "g/L")),
            conversion_factor_numerator=2,
            conversion_factor_denominator=1,
        )
        db.add(micro)
        db.flush()
        new_output = micro.id

    def assert_unreviewed():
        unreviewed = {**spec, "output": {"unit_id": str(new_output)}}
        for response in (
            client.post(
                f"/api/experiments/{experiment}/responses/preview",
                json={"run_id": str(runs[0]), "spec": unreviewed},
            ),
            client.post(f"/api/runs/{runs[0]}/quantities/preview", json=unreviewed),
        ):
            assert response.status_code == 409, response.text
            assert response.json()["detail"]["code"] == "output_conversion_not_approved"

    assert_unreviewed()
    approve_copper(api_client, new_output if copper_uses_new_unit else kg)
    api_client(principal=actor, client=client)
    assert_unreviewed()
    if copper_uses_new_unit:
        with Session(engine) as db, db.begin():
            db.get_one(Unit, new_output).conversion_factor_numerator = 3
    admitted = _recompute(client, experiment, selection)
    assert admitted.status_code == 202, admitted.text

    with Session(engine) as db, db.begin():
        db.get_one(Unit, output_id).conversion_factor_denominator = 2000
    stale = _recompute(client, experiment, selection)
    assert stale.status_code == 409, stale.text
    assert stale.json()["detail"] == {
        "code": "pilot_plan_stale",
        "metric_code": "product_mass_fraction",
        "changed_rows": [{"table": "units", "key": str(output_id)}],
    }


def _titer_run(fixture, basis, observations, *, partner=None, density=None, density_unit="kg/L"):
    primary_code, primary_symbol = {
        "concentration": ("product_concentration", "g/L"),
        "cell_content": ("product_cell_content", "g/g"),
        "mass_fraction": ("product_mass_fraction", "wt%"),
        "active_titer": ("product_active_titer", "U/mL"),
    }[basis]
    partner_code, partner_symbol = (
        ("dry_cell_weight", "g/L") if basis == "cell_content" else ("broth_density", density_unit)
    )
    with Session(fixture.engine) as db:
        run = db.get_one(Run, fixture.run_id)
        primary = db.scalar(select(MeasurementType).where(MeasurementType.code == primary_code))
        primary_unit = db.scalar(select(Unit).where(Unit.symbol == primary_symbol))
        assert primary is not None and primary_unit is not None
        primary.default_unit_id = primary_unit.id
        metrics = [(primary, primary_unit)]
        if partner is not None:
            other = db.scalar(select(MeasurementType).where(MeasurementType.code == partner_code))
            other_unit = db.scalar(select(Unit).where(Unit.symbol == partner_symbol))
            assert other is not None and other_unit is not None
            other.default_unit_id = other_unit.id
            metrics.append((other, other_unit))
        db.flush()
        plan = fixture.plan.model_copy(
            update={
                "metrics": [
                    PilotMetricApproval(
                        metric_id=metric.id,
                        canonical_unit_id=unit.id,
                        source_unit_ids=[unit.id],
                        absent_unit="withhold",
                        rationale="Synthetic assay with a declared unit",
                        conversions=[],
                    )
                    for metric, unit in metrics
                ]
            }
        )
        fixture.plan = refresh_fixture_plan(db, plan)
        original = db.scalar(select(DataSource).where(DataSource.run_id == run.id))
        assert original is not None and run.origin_ts_utc is not None
        source = DataSource(
            run_id=run.id,
            workspace_id=run.workspace_id,
            source_type="csv",
            source_kind="assay",
            uploaded_file_id=original.uploaded_file_id,
            checksum=original.checksum,
        )
        db.add(source)
        db.flush()
        segment = ensure_source_segment(
            db,
            source,
            channel_key="assays",
            channel_kind="assay_results",
            coordinate_frame="sample_collection",
        )
        resolver = load_unit_resolver(db)
        fingerprints = unit_evidence_fingerprints(db)
        for index, (draw_hours, value) in enumerate(observations):
            sample = create_sample(
                db,
                run_id=run.id,
                run_origin=run.origin_ts_utc,
                sample_code=f"sample-{index + 1}",
                sample_ts_utc=run.origin_ts_utc + timedelta(hours=draw_hours),
            )
            for metric, unit in metrics:
                measured = value if metric.id == primary.id else (partner or {}).get(index)
                if measured is not None:
                    create_assay_result(
                        db,
                        workspace_id=run.workspace_id,
                        sample=sample,
                        metric=metric,
                        unit=unit,
                        resolver=resolver,
                        catalogue_fingerprint=fingerprints[str(metric.id)],
                        value_numeric=measured,
                        data_source_id=source.id,
                        acquisition_source_segment=segment,
                        result_metadata={"analysis_time_hours": 35},
                    )
        db.add(
            RunEvent(
                run_id=run.id,
                event_type="harvest",
                event_kind="final_harvest",
                event_ts_utc=run.origin_ts_utc + timedelta(hours=30),
            )
        )
        output_unit = (
            primary_unit
            if basis == "active_titer"
            else db.scalar(select(Unit).where(Unit.symbol == "g/L"))
        )
        assert output_unit is not None
        fixture.spec = ScientificSpecV1.model_validate(
            {
                "input": {
                    "metric_id": primary.id,
                    "source_kind": "assay_results",
                    "titer_basis": basis,
                    "density_kg_per_l": density,
                },
                "selection": {
                    "window": {
                        "kind": "event",
                        "event": {
                            "policy": "unique_event_kind:v1",
                            "event_kind": "final_harvest",
                        },
                    }
                },
                "calculation": {
                    "method": "event_value:v1",
                    "parameters": {
                        "selection": "prior",
                        "tolerance_hours": 4,
                        "tolerance_rule": "event_value_tolerance_by_source:v1",
                    },
                },
                "output": {"unit_id": output_unit.id},
            }
        )
        db.commit()


@pytest.mark.reference
@pytest.mark.parametrize("scalar_fixture", [10.0], indirect=True)
def test_harvest_uses_draw_time_within_four_hours_and_never_on_a_continuous_run(scalar_fixture):
    _titer_run(scalar_fixture, "concentration", [(26.0, 3.1), (30.5, 9.0)])
    prepared, _ = prepare(scalar_fixture)
    result = prepared.context.result
    assert (result.outcome, result.value, result.time_hours, result.distance_hours) == (
        "value",
        3.1,
        26.0,
        4.0,
    )
    assert result.titer_basis == "concentration"
    with Session(scalar_fixture.engine) as db:
        db.get_one(Run, scalar_fixture.run_id).operation_mode = "continuous"
        db.execute(delete(RunEvent).where(RunEvent.run_id == scalar_fixture.run_id))
        db.commit()
    continuous, _ = prepare(scalar_fixture)
    assert continuous.context.result.reason == "harvest_continuous_run"


@pytest.mark.parametrize("scalar_fixture", [10.0], indirect=True)
@pytest.mark.parametrize(
    ("basis", "reading", "partner", "density", "expected"),
    [
        ("cell_content", 0.12, {0: 25.0}, None, 3.0),
        ("cell_content", 0.12, {1: 25.0}, None, None),
        ("mass_fraction", 8.0, {0: 1.04}, None, 83.2),
        ("mass_fraction", 8.0, None, 1.04, 83.2),
        ("mass_fraction", 8.0, None, None, None),
    ],
)
def test_titer_converts_with_the_same_sample_or_declared_density(
    scalar_fixture, basis, reading, partner, density, expected
):
    fixture = scalar_fixture
    _titer_run(fixture, basis, [(26.0, reading), (30.5, reading)], partner=partner, density=density)
    prepared, guard = prepare(fixture)
    result = prepared.context.result
    assert result.titer_basis == basis
    [evidence] = result.titer_partners
    if expected is None:
        assert result.reason == "titer_partner_missing"
        assert evidence.sample_code == "sample-1"
    else:
        assert result.value == pytest.approx(expected)
        assert evidence.value == (25.0 if basis == "cell_content" else 1.04)
        assert (evidence.assay_result_id is None) == (density is not None)
        if basis == "cell_content":
            published = publish(fixture, prepared, guard)
            assert (
                replay_retained_scalar(
                    fixture.engine,
                    fixture.actor,
                    published.execution_id,
                    storage_root=fixture.root,
                    checkpoint=guard.check_active,
                )
                == result
            )


@pytest.mark.parametrize("scalar_fixture", [10.0], indirect=True)
def test_active_titer_keeps_activity_units_and_refuses_mass_conversion(scalar_fixture):
    fixture = scalar_fixture
    _titer_run(fixture, "active_titer", [(26.0, 17)])
    prepared, _ = prepare(fixture)
    assert prepared.context.result.value == 17
    assert prepared.context.result.titer_basis == "active_titer"
    assert (
        next(
            unit.symbol for unit in prepared.context.units if unit.id == fixture.spec.output.unit_id
        )
        == "U/mL"
    )
    with Session(fixture.engine) as db:
        mass = db.scalar(select(Unit.id).where(Unit.symbol == "g/L"))
    payload = fixture.spec.model_dump(mode="json")
    payload["output"]["unit_id"] = str(mass)
    fixture.spec = ScientificSpecV1.model_validate(payload)
    refused, _ = prepare(fixture)
    assert refused.context.result.reason == "output_unit_incompatible"


def test_harvest_tolerance_choices(responses):
    client, engine, _, catalogue = responses
    experiment, _, _ = _experiment_with_runs(client, engine, runs=0)
    rules = [
        ("temperature", "measurements", 1 / 6),
        ("do", "measurements", 1 / 6),
        ("ph", "measurements", 1 / 6),
        ("product_concentration", "measurements", 1),
        ("product_concentration", "assay_results", 4),
    ]
    with Session(engine) as db:
        metrics = {metric.code: metric.id for metric in db.scalars(select(MeasurementType))}
    specs: dict[str, Any] = {
        f"{code} from {source}": {
            "input": {"metric_id": str(metrics[code]), "source_kind": source},
            "output": {"unit_id": str(catalogue["unit_id"])},
            "selection": {
                "window": {
                    "kind": "event",
                    "event": {
                        "policy": "unique_event_kind:v1",
                        "event_kind": "final_harvest",
                    },
                }
            },
            "calculation": {
                "method": "event_value:v1",
                "parameters": {
                    "selection": "prior",
                    "tolerance_hours": hours,
                    "tolerance_rule": "event_value_tolerance_by_source:v1",
                },
            },
        }
        for code, source, hours in rules
    }
    response = _put_responses(
        client,
        experiment,
        {
            "responses": [
                {"label": label, "position": index, "is_primary": index == 1, "spec": spec}
                for index, (label, spec) in enumerate(specs.items(), 1)
            ]
        },
    )
    assert response.status_code == 200, response.text

    def choice(definition):
        choices = definition["active_spec"]["choices"]
        return next(row for row in choices if row["key"] == "event_value_tolerance")

    definitions = _versions(client, experiment)
    for (code, source, hours), label in zip(rules, specs, strict=True):
        stored = choice(definitions[label])
        assert stored["origin"]["rule_id"] == "event_value_tolerance_by_source", (code, source)
        assert stored["value"] == hours, (code, source)

    label = "product_concentration from assay_results"
    definition, spec = definitions[label], specs[label]
    params = spec["calculation"]["parameters"]
    params["tolerance_hours"] = 5
    revision = {"responses": [{"id": definition["id"], "spec": spec}]}
    refused = _put_responses(client, experiment, revision)
    assert refused.status_code == 422, refused.text
    del params["tolerance_rule"]
    edited = _put_responses(client, experiment, revision)
    assert edited.status_code == 200, edited.text
    stored = choice(_versions(client, experiment)[label])
    assert (stored["origin"]["kind"], stored["value"]) == ("person", 5)


@pytest.mark.parametrize("scalar_fixture", [10.0], indirect=True)
def test_partner_approval_protects_the_published_titer(
    scalar_fixture, api_client, guarded_database
):
    fixture = scalar_fixture
    client = api_client(principal=fixture.actor)
    experiment, _, _ = _experiment_with_runs(client, fixture.engine, runs=0)
    _titer_run(fixture, "cell_content", [(26.0, 0.12)], partner={0: 25.0})
    with Session(fixture.engine) as db, db.begin():
        db.get_one(Run, fixture.run_id).experiment_id = experiment
        register_pilot_plan(db, plan=fixture.plan, operator="Reviewer", activate=True)
    spec = fixture.spec.model_dump(mode="json")
    written = _put_responses(
        client,
        experiment,
        {"responses": [{"label": "Titer", "position": 1, "is_primary": True, "spec": spec}]},
    )
    assert written.status_code == 200, written.text
    version = _versions(client, experiment)["Titer"]["active_spec"]["id"]
    selection = {"run_ids": [str(fixture.run_id)], "spec_version_ids": [version]}

    def calculate():
        admitted = _recompute(client, experiment, selection)
        assert admitted.status_code == 202, admitted.text
        publish_claimed_response(
            fixture.engine,
            claim_response(fixture.engine),
            database_url=guarded_database.database_url,
            storage_root=fixture.root,
        )

    def cell():
        matrix = client.get(f"/api/experiments/{experiment}/matrix")
        assert matrix.status_code == 200, matrix.text
        return matrix.json()["rows"][0]["cells"][0]

    calculate()
    assert cell()["scalar"]["value"] == pytest.approx(3.0)
    with Session(fixture.engine) as db, db.begin():
        db.scalars(
            select(MeasurementType).filter_by(code="dry_cell_weight")
        ).one().description = "Biomass"
    calculate()
    prior = cell()
    assert prior["scalar"]["value"] == pytest.approx(3.0)
    with Session(fixture.engine) as db, db.begin():
        partner = db.scalars(select(MeasurementType).filter_by(code="dry_cell_weight")).one()
        partner.basis = "dry weight"
    with fixture.engine.connect() as connection:
        check_recompute(connection, stopping=lambda: False)
    assert claim_response(fixture.engine) is None
    assert cell()["analysis_result_id"] == prior["analysis_result_id"]
    for refusal in (
        _recompute(client, experiment, selection),
        client.post(f"/api/runs/{fixture.run_id}/quantities/preview", json=spec),
        client.post(
            f"/api/experiments/{experiment}/responses/preview",
            json={"run_id": str(fixture.run_id), "spec": spec},
        ),
    ):
        assert refusal.status_code == 409, refusal.text
        assert refusal.json()["detail"]["code"] == "pilot_plan_stale"
        assert refusal.json()["detail"]["metric_code"] == "dry_cell_weight"


@pytest.mark.reference
@pytest.mark.parametrize("scalar_fixture", [10.0], indirect=True)
def test_shipped_density_in_grams_per_litre_can_supply_a_mass_fraction(scalar_fixture):
    _titer_run(
        scalar_fixture, "mass_fraction", [(26.0, 8.0)], partner={0: 1040.0}, density_unit="g/L"
    )
    prepared, _ = prepare(scalar_fixture)
    assert prepared.context.result.value == pytest.approx(83.2)
    assert prepared.context.result.titer_partners[0].value == pytest.approx(1.04)
