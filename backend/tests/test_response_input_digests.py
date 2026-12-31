"""Exercise catalogue and approval freshness through published response results."""

from uuid import UUID

import pytest
from sqlalchemy import inspect, select, text
from sqlalchemy.orm import Session

from app.models.domain import (
    AnalysisResult,
    ExperimentResponseSpecVersion,
    MeasurementType,
    PilotCatalogueRegistration,
    ScientificRateUnit,
    Species,
    SpeciesPart,
    Unit,
    UnitAlias,
)
from app.schemas.catalogue_readiness import RateApproval, RateUnitPin
from app.schemas.scientific_specs import ScientificSpecV1, SpecOutput
from app.services.pilot_catalogue_plans import register_pilot_plan
from app.services.pilot_plan_selection import registered_plan
from app.services.response_input_digests import ResponseCatalogue
from tests.response_fixtures import (
    _activate_plan,
    _plan,
    _put_responses,
    _recompute,
    _versions,
    publish_next_response,
)
from tests.response_fixtures import responses as responses
from tests.response_fixtures import retained_study as retained_study

pytestmark = pytest.mark.integration


def _assert_freshness(study, reasons):
    matrix = study.client.get(f"/api/experiments/{study.experiment_id}/matrix")
    assert matrix.status_code == 200, matrix.text
    [row] = matrix.json()["rows"]
    [cell] = row["cells"]
    assert cell["freshness"] == ("stale" if reasons else "current")
    assert cell["freshness_reasons"] == reasons
    history = study.client.get(
        f"/api/experiments/{study.experiment_id}/responses/{study.response_id}/history",
        params={"run_id": str(study.run_id)},
    )
    assert history.status_code == 200, history.text
    entry = next(
        entry
        for entry in history.json()["entries"]
        if entry["analysis_result_id"] == cell["analysis_result_id"]
    )
    assert entry["publication"]["freshness_reasons"] == reasons
    return cell


def _unrelated_unit():
    return Unit(symbol="separate-symbol", name="Separate unit", unit_type="test")


def _assert_stales_until_deleted(study, build):
    """Add one row, expect the result to go stale, then delete it and expect it back."""
    with Session(study.engine) as db, db.begin():
        row = build(db)
        db.add(row)
        db.flush()
        identity = type(row), inspect(row).identity
    _assert_freshness(study, ["catalogue_changed"])
    with Session(study.engine) as db, db.begin():
        db.delete(db.get_one(*identity))
    _assert_freshness(study, [])


def test_only_writes_to_the_consumed_catalogue_stale_the_result(retained_study):
    study = retained_study
    publish_next_response(study)
    unit_id = study.catalogue["unit_id"]
    with Session(study.engine) as db, db.begin():
        other = _unrelated_unit()
        db.add_all(
            [
                other,
                MeasurementType(code="separate_metric", name="Separate metric"),
                Species(code="separate_species", name="Separate species"),
            ]
        )
        db.flush()
        other_id = other.id
        symbol = db.get_one(Unit, unit_id).symbol
    _assert_freshness(study, [])

    _assert_stales_until_deleted(
        study, lambda _: UnitAlias(unit_id=unit_id, alias="another-spelling")
    )
    _assert_stales_until_deleted(study, lambda _: UnitAlias(unit_id=other_id, alias=f" {symbol}"))
    _assert_stales_until_deleted(
        study,
        lambda db: Unit(
            symbol="derived-symbol",
            name="New derived unit",
            unit_type=db.get_one(Unit, unit_id).unit_type,
            base_unit_id=unit_id,
            conversion_factor_numerator=2,
            conversion_factor_denominator=1,
        ),
    )
    with Session(study.engine) as db, db.begin():
        unit = db.get_one(Unit, unit_id)
        original = unit.name, unit.updated_at
        unit.name = "Renamed unit"
    _assert_freshness(study, ["catalogue_changed"])
    with Session(study.engine) as db, db.begin():
        unit = db.get_one(Unit, unit_id)
        unit.name, unit.updated_at = original
    _assert_freshness(study, [])

    with Session(study.engine) as db, db.begin():
        db.get_one(MeasurementType, study.catalogue["metric_id"]).name = "Renamed metric"
    _assert_freshness(study, ["catalogue_changed"])


@pytest.mark.parametrize("retained_study", [("ammonia_conc", "mM")], indirect=True)
def test_changes_to_the_metrics_species_or_parts_stale_the_result(retained_study):
    study = retained_study
    publish_next_response(study)
    with Session(study.engine) as db:
        species = db.get_one(MeasurementType, study.catalogue["metric_id"]).species
    _assert_stales_until_deleted(
        study,
        lambda _: SpeciesPart(species_code=species, gives_species="nitrogen", gives_moles=1),
    )
    with Session(study.engine) as db, db.begin():
        db.get_one(Species, species).name = "Renamed conversion species"
    _assert_freshness(study, ["catalogue_changed"])


def test_only_changes_to_the_consumed_approval_stale_the_result(retained_study):
    study = retained_study
    publish_next_response(study)
    with Session(study.engine) as db, db.begin():
        unit = _unrelated_unit()
        db.add(unit)
        db.flush()
        metric = MeasurementType(
            code="other_approval", name="Other approval", default_unit_id=unit.id
        )
        db.add(metric)
        db.flush()
        first = _plan(db, study.catalogue, **study.plan)
        [other] = _plan(db, {"metric_id": metric.id, "unit_id": unit.id}).metrics
        plan = first.model_copy(update={"metrics": [*first.metrics, other]})
        register_pilot_plan(db, plan=plan, operator="test-operator", activate=True)
    _assert_freshness(study, [])

    first, other = plan.metrics
    with Session(study.engine) as db, db.begin():
        other = other.model_copy(update={"rationale": "Changed unrelated approval"})
        plan = plan.model_copy(update={"metrics": [other, first]})
        register_pilot_plan(db, plan=plan, operator="test-operator", activate=True)
    _assert_freshness(study, [])

    with Session(study.engine) as db, db.begin():
        first = first.model_copy(update={"absent_unit": "adopt_canonical"})
        plan = plan.model_copy(update={"metrics": [other, first]})
        register_pilot_plan(db, plan=plan, operator="test-operator", activate=True)
    _assert_freshness(study, ["plan_changed"])


def test_publication_digest_matches_reordered_catalogue_rows_in_fresh_sessions(retained_study):
    study = retained_study
    publish_next_response(study)
    with Session(study.engine) as db, db.begin():
        unit_id = study.catalogue["unit_id"]
        unit = Unit(
            symbol="order-test-unit",
            name="Derived unit",
            unit_type="test",
            base_unit_id=unit_id,
            conversion_factor_numerator=2,
            conversion_factor_denominator=1,
        )
        db.add(unit)
        db.flush()
        db.add_all(
            [
                UnitAlias(unit_id=unit_id, alias="order-test-root-alias"),
                UnitAlias(unit_id=unit.id, alias="order-test-derived-alias"),
            ]
        )
    plan_id = _activate_plan(study.engine, study.catalogue, **study.plan)
    admitted = _recompute(study.client, study.experiment_id, study.selection)
    assert admitted.status_code == 202, admitted.text
    publish_next_response(study)
    cell = _assert_freshness(study, [])

    for descending in (False, True):
        with Session(study.engine) as db:
            if descending:
                db.execute(text("SET LOCAL TIME ZONE 'Pacific/Auckland'"))
            units = db.scalars(select(Unit).order_by(Unit.id.desc() if descending else Unit.id))
            aliases = db.scalars(
                select(UnitAlias).order_by(UnitAlias.id.desc() if descending else UnitAlias.id)
            )
            version = db.get_one(ExperimentResponseSpecVersion, UUID(cell["spec_version_id"]))
            [approval] = registered_plan(db.get_one(PilotCatalogueRegistration, plan_id)).metrics
            result = db.get_one(AnalysisResult, UUID(cell["analysis_result_id"]))
            assert result.plan_approval_digest is not None
            catalogue = ResponseCatalogue(db, units, aliases)
            assert catalogue.digest(ScientificSpecV1.model_validate(version.spec), approval) == (
                result.catalogue_digest
            )


def test_rate_uses_its_own_relation_and_approval(retained_study):
    study = retained_study
    publish_next_response(study)
    basis = study.catalogue["unit_id"]
    with Session(study.engine) as db, db.begin():
        linear = Unit(symbol="synthetic/h", name="Synthetic rate", unit_type="test")
        inverse = Unit(symbol="synthetic-1/h", name="Synthetic inverse hour", unit_type="test")
        db.add_all([linear, inverse])
        db.flush()
        output = linear.id
        pins = [
            RateUnitPin(output_unit_id=output, numerator_unit_id=basis),
            RateUnitPin(output_unit_id=inverse.id, numerator_unit_id=None),
        ]
        rates = [
            RateApproval(
                fit=fit,
                input_basis=SpecOutput(unit_id=basis),
                output_unit_id=pin.output_unit_id,
                rationale="Reviewed rate",
            )
            for fit, pin in zip(("linear", "log_linear"), pins, strict=True)
        ]
        db.add_all(ScientificRateUnit(**pin.model_dump()) for pin in pins)
        plan = _plan(db, study.catalogue, **study.plan)
        approval = plan.metrics[0].model_copy(update={"rate_approvals": rates})
        plan = plan.model_copy(update={"metrics": [approval], "rate_units": pins})
        register_pilot_plan(db, plan=plan, operator="test-operator", activate=True)
    _assert_freshness(study, [])

    definition = {
        "id": study.response_id,
        "label": "Mean",
        "position": 1,
        "is_primary": True,
        "spec": {
            "input": {
                "metric_id": str(study.catalogue["metric_id"]),
                "source_kind": "measurements",
            },
            "calculation": {
                "method": "rate:v1",
                "parameters": {"input_basis": {"unit_id": str(basis)}},
            },
            "output": {"unit_id": str(output)},
        },
    }
    edited = _put_responses(study.client, study.experiment_id, {"responses": [definition]})
    assert edited.status_code == 200, edited.text
    version = _versions(study.client, study.experiment_id)["Mean"]["active_spec"]["id"]
    admitted = _recompute(
        study.client, study.experiment_id, {**study.selection, "spec_version_ids": [version]}
    )
    assert admitted.status_code == 202, admitted.text
    publish_next_response(study)
    _assert_freshness(study, [])

    linear_rate, inverse_rate = rates
    with Session(study.engine) as db, db.begin():
        inverse_rate = inverse_rate.model_copy(update={"rationale": "Updated log approval"})
        approval = plan.metrics[0].model_copy(
            update={"rate_approvals": [inverse_rate, linear_rate]}
        )
        plan = plan.model_copy(update={"metrics": [approval]})
        register_pilot_plan(db, plan=plan, operator="test-operator", activate=True)
    _assert_freshness(study, [])

    with Session(study.engine) as db, db.begin():
        linear_rate = linear_rate.model_copy(update={"rationale": "Updated linear approval"})
        approval = plan.metrics[0].model_copy(
            update={"rate_approvals": [inverse_rate, linear_rate]}
        )
        plan = plan.model_copy(update={"metrics": [approval]})
        register_pilot_plan(db, plan=plan, operator="test-operator", activate=True)
    _assert_freshness(study, ["plan_changed"])

    with Session(study.engine) as db, db.begin():
        db.delete(db.get_one(ScientificRateUnit, output))
    _assert_freshness(study, ["catalogue_changed", "plan_changed"])
